/* MiniLab 3 fw1 (build 1466) — 双键盘模式 ("dual keyboard"): pads 1-7 play the
 * diatonic chords of the current key, the keyboard plays single notes.
 *
 * Second module of the extension area: its code is linked right after ml3x_chordsel.S
 * (0x0803717C.., page 110 tail), except ml3x_chord / ml3x_put (section .text.ml3x_chord),
 * its read-only data and the black box (ml3x_diag.S) in page 111 (0x08037800..).
 * The dual keyboard paths and the knob hook call
 * ml3x_probe first (black box, which reports over USB MIDI; keeps r0-r3 and ip).
 * The pass paths (dual keyboard off) do not touch anything but the black box tag byte: they
 * re-execute the two replaced instructions and continue in the stock function with the registers
 * and the stack exactly as v18 leaves them (lr = the address after our bl, which no stock code
 * reads there). (cs3 counted the button pass path through the probe and lost lr there: every
 * button press looped into the stock function with a drifting stack until the device faulted.)
 * Every stock address below was read from the v18 image; tools/verify.py decodes every
 * hook from the final image bytes.
 *
 * Hooks (4 bytes each, encoded by build.py from the linker symbol table):
 *   H1 0x080132F0  bl   ml3x_enc    was  movs r4,r0 ; movs r6,r1         (control value hub FUN_080132EC, after its prologue; cs9)
 *   H2 0x0801D8F0  bl   ml3x_btn    was  movs r4,r0 ; movs r6,r1         (raw button layer FUN_0801D8EC, after its prologue)
 *   H3 0x080130D8  bl   ml3x_pad    was  movs r4,r1 ; movs r1,#0x29      (pad dispatcher FUN_080130D4, after its prologue)
 *   H5 0x0800E288  bl   ml3x_play   was  mov r7,r10 ; mov r6,r9          (play engine FUN_0800E284, after its prologue)
 * cs2-cs4 hooked the entry of H2 / H3 / H5 (their prologues replaced by a b.w). On the device every
 * pad, key and button event then HardFaulted at that b.w before one of our instructions had run (cs4
 * fault record: PC = the hook, thread mode, every register exactly as at the entry; its "CFSR = 0"
 * says nothing -- a Cortex-M0+ has no CFSR), while H1 (cs2-cs8: a bl inside FUN_08023718's knob
 * branch) and
 * the two cs1 hooks -- a bl inside the running stock function -- always worked; the emulator ran both
 * forms. cs5 uses the working form everywhere: the stock prologue runs first, our bl replaces the
 * next two instructions, the pass path re-executes them and returns to the stock code with `bx lr`
 * (lr is dead there: dead_at() in tools/emu.py proves it per stock function; H5 gets
 * lr = r11 back because the stock pushes it as the save of r11). The dual paths return to the
 * caller through the return address the stock prologue saved at [sp+20] (H1 / H2 / H3) or through a
 * second stock-like frame (H5, see ml3x_play). Every hook body starts with a "touch": the tag byte
 * of the black box is set before anything else, so a record tells whether the body was reached at
 * all (tags 0x20 / 0x30 / 0x40 = reached; 0x21 / 0x31 / 0x41 = dual keyboard path, via the probe;
 * H1 has no touch: its probe runs for the main encoder and knob 1 only, tag 0x10).
 * The dispatcher is the only caller of the four pad handlers (FUN_08012198 value part 1,
 * FUN_0801288C value part 2 = Note On, FUN_08012E94 release, FUN_080127CC pressure; one
 * bl call site each), and those send the pad notes before any router sees them, so the
 * pads are taken over at the dispatcher entry: dual on + stock UI state 0 + pad id
 * PAD_ID0..PAD_ID1-1 (0x1E..0x25, the stock's own numbering) -> our handler, everything
 * else runs the stock code. (cs4-cs6 took 0x1C..0x23: pads 1/2 stayed stock, pads 7/8
 * sent stock notes, and pad n played the chord of pad n-2.)
 * The stock's two "activity" calls it makes first for value events (FUN_0801033C resets
 * an editor sub-state, FUN_0800DC60 restarts the display sleep timer) are not made for
 * pads in dual mode: a pad then neither wakes the display nor restarts its sleep timer.
 * A release for a pad this mode did not press (held when the mode was entered) goes back
 * to the stock code, which owns that pad's Note Off.
 *
 * Operation
 *   The knob hook H1 sits in FUN_080132EC, where the stock hands every knob / encoder event to
 *   its value hub: r0 = controller object, r1 = control id, r2 = the value -- for an encoder the
 *   per-event delta (s16; cs8 read it as an absolute position and so took every turn for a right
 *   one), and this is before the stock splits the event into a Shift combo or a plain knob
 *   (FUN_0800AECC inside that function -- where cs8's Shift+knob 1 events disappeared). Any id
 *   but the main encoder (0xC) and knob 1 (0xD) is the stock's, untouched.
 *   Shift + knob 1, stock state 0:   delta * ENC_CW > 0 = right = enter, < 0 = left = leave
 *                                        (swallowed, MIDI marker 'D'; popup "Dual KB ON" /
 *                                        "Dual KB OFF"); a turn that changes nothing shows the
 *                                        popup again, swallowed too. After each of these popups
 *                                        knob 1 stays swallowed until POPEND = tick + HOLD_MS,
 *                                        Shift or not; outside that window knob 1 without Shift
 *                                        is the stock's knob.
 *   Entering / leaving sends All Notes Off (CC 123) on the keyboard channel.
 *   any other stock UI state (S[0x29] != 0): everything is stock
 *   main encoder, stock state 0, Shift not held, stock chord mode on (S[0] != 0) or dual
 *   keyboard on:  chord type -1 / +1 by the delta's sign (ml3x_step in ml3x_chordsel.S:
 *                                        B[0x22] + B[], MIDI marker 'C', popup "Chord Type" /
 *                                        <name>), swallowed; for STEP_MS after a step every main
 *                                        encoder event is swallowed (one step per step, no jumping).
 *                                        Any other state (Shift held
 *                                        included): the stock's main encoder.
 *   Oct+/Oct- without Shift, dual on:    pad octave -4..+4 (swallowed, MIDI marker 'P',
 *                                        popup "Pad Octave" / "+n"; sounding pad chords
 *                                        released); with Shift they stay
 *                                        stock = transpose (the key)
 *   pads 1-7, dual on:                   chords on the keyboard channel C[0]&0xF; pad 8: LED only;
 *                                        pressure events swallowed (nothing sent: like a key)
 *   pad LEDs:                            the stock's own two calls for a pad in its pad mode 0
 *                                        (FUN_0800D07C colour, FUN_0800E954 set -- ml3x_padled)
 *                                        plus its "pad held" bit (ml3x_held), so the stock's LED
 *                                        refresh, run by every key event, leaves a held pad lit
 *   keyboard, dual on:                   S[0] (chord mode) forced to 0 inside the play engine
 * (cs4-cs6 had no popups and lit nothing: they set the LED object's latch bits
 * FUN_08021FC6, which are not the light. The popups are the stock's two-line popup
 * FUN_08021624(display, line1, line2, 1) -- what it shows for "Not Enough Notes" --, called
 * from the knob / button contexts as in cs2/cs3; on the device it has not been seen working
 * yet: if the screen misbehaves, the `blx POPUP2` sites are the ones to remove.)
 * Every stock number of the pads / LEDs / popup (KCTRL, PAD_*, LEDLOOKUP, LEDSETF, DISP,
 * POPUP2) comes from tools/ml3x_layout.py, which pins the stock bytes it was read from
 * (tools/verify.py compares them with the stock image).
 *
 * Chord for pad n (0..6):  base = 48 + 12*padOct + S[2]   (S[2] = stock transpose, -11..+11)
 *   type B[0x22] in 3..12 (Maj/min families): diatonic, scale thirds stacked on degree n,
 *       note count = B[0]; minor scale for min/min7/min9/min11 (4,8,10,12), else major
 *   otherwise (Octave/Fifth/sus2/sus4/Off/User): the live chord B[] on each major-scale root
 *
 * Our state lives at 0x20020000: stock .bss ends at 0x20006BFC and the initial SP is
 * 0x20024000 (both read from the reset handler), so this block is 128 KB above every
 * static variable and 16 KB below the stack top. Every hook tests the flags word against
 * the constant FON (0x444B3101), which random power-on SRAM cannot produce; ml3x_st
 * zeroes the block on the first use. A soft reset keeps the block, a power cycle clears it.
 */
    .syntax unified
    .cpu cortex-m0plus
    .thumb
    .section .text.ml3x_dual, "ax"
    .include "ml3x_defs.inc"              /* ST, STMAGIC, FON, FOFF, HELD..CNT, DIAG, the tags / markers, KCTRL, PAD_*, LEDLOOKUP,
                                         * LEDSETF, DISP, POPUP2: from tools/ml3x_layout.py (generated; one layout for all) */
    .equ OBJ,        0x20000EB8      /* state object */
    .equ S0,         OBJ + 0x3D6     /* S[0]  chord mode on */
    .equ S2,         OBJ + 0x3DA     /* S[2]  transpose, semitones -11..+11 */
        .equ S29,        OBJ + 0x428     /* S[0x29] pad mode 0..6, 0 = normal */
    .equ S3,         OBJ + 0x3DC     /* S[3]  keyboard octave -4..+4 (stock FUN_08023364 group 0) */
    .equ B0,         OBJ + 0x382     /* B[0]  live chord note count (root included) */
    .equ B22,        OBJ + 0x3C6     /* B[0x22] chord type slot 0..13 = obj + 2*(0x22+0x10) + 0x362 */
    .equ C0,         OBJ + 0x3CA     /* C[0]  keyboard MIDI channel: stock status = 0x90 | (C[0] & 0xF),
                                       * 0x0800E2D8 bl FUN_0800CE14(obj, 0) = obj + 2*0x34 + 0x362, used at 0x0800E404 */
    .equ SHIFTP,     0x20000B68      /* keyboard controller flag word, bit 22 = Shift (id 0x16) held */
    .equ MGRLIT,     0x08036770      /* mgr pointer literal; [mgr+0x20] = MIDI send object */
    .equ MIDSEND,    0x0800DCF5      /* FUN_0800DCF4(obj, ev[3])  ev = {status, data1, data2} */
    .equ PLAY_BODY,  0x0800E28D      /* FUN_0800E284: mov r5,r8 ; push {r5,r6,r7,lr} ... (after the hook) */
/* Layout: ml3x_st / ml3x_enc / ml3x_btn keep a small literal pool each; everything from
 * ml3x_pad to ml3x_alloff shares one pool at the end, ml3x_chord / ml3x_put (linked in
 * page 111) one of their own (a literal must be within 1 KB ahead).
 * Stack rule: every hooked stock function is entered with sp = 0 (mod 8) and every hook sits
 * right after a stock prologue that reserved a multiple of 8 (H1 / H2 / H3 24 B, H5 20 B),
 * so at H1 / H2 / H3 our bl and every helper run with sp = 0 (mod 8). H5 is hooked at
 * sp = 4 (mod 8) and must make its own frame 4 (mod 8) first, like the stock body. */
/* ================================================================== */
/* ml3x_st: -> r0 = ST. Zeroes the block when the magic is missing (then: flags off, VEL = VEL0,
 * PACK = PACK0). Clobbers r1-r3. */
    .global ml3x_st
    .thumb_func
ml3x_st:
    ldr     r0, =ST
    ldr     r1, [r0]
    ldr     r2, =STMAGIC
    cmp     r1, r2
    beq     ml3x_st_ok
    movs    r1, #0
    movs    r3, #ST_INIT_WORDS
    adds    r0, #(POPEND - ST)
ml3x_st_loop:
    str     r1, [r0]               /* POPEND .. ST */
    subs    r0, #4
    subs    r3, #1
    bne     ml3x_st_loop
    adds    r0, #4                  /* ST again */
    str     r2, [r0]
    ldr     r1, =FOFF
    str     r1, [r0, #(ST4 - ST)]
    movs    r1, #VEL0               /* cs14: the pads' velocity (a zero would be a Note Off to every receiver) */
    strb    r1, [r0, #(VEL - ST)]
    movs    r1, #PACK0              /* ... and triads, key C, root position */
    strb    r1, [r0, #(PACK - ST)]
ml3x_st_ok:
    bx      lr
ml3x_p_st:
    .ltorg
    .ltorg
/* ================================================================== */
/* H1. Entered by `bl` from 0x080132F0, right after the stock prologue of the control
 * value hub FUN_080132EC (`push {r4,r5,r6,lr} ; sub sp,#8`, 24 B): sp = entry - 24 with the
 * caller's r4-r6 at [sp+8..16] and its return address at [sp+20], lr = 0x080132F3.
 * r0 = controller object, r1 = control id, r2 = the value: for an encoder the per-event delta
 * (FUN_08013344 loads (s16) ev[4]; the stock adds it to its knob position, FUN_08024EC0).
 * This is the one place every knob / encoder event passes through before the stock decides
 * between a Shift combo and a plain knob (FUN_0800AECC inside this function), so knob 1 is
 * ours with Shift or without, and the main encoder reaches us without any combo.
 * Only the main encoder (id 0xC) and knob 1 (id 0xD) are looked at. Everything else -- and
 * whatever the rules below hand back -- re-executes the two replaced instructions
 * (movs r4,r0 ; movs r6,r1) and returns to 0x080132F4 with `bx lr`: r0-r3 (the value in r2
 * included: the stock's next instruction is `movs r5,r2`) and the stock frame as they were.
 * A swallowed event returns to the caller with sp = entry (the stock frame dropped, r4-r6
 * never changed); FUN_08013344 ignores the return value.
 *   knob 1:   inside the hold window (tick < POPEND) -> swallowed, whatever else is true;
 *             stock state S[0x29] != 0 or Shift not held -> the stock's knob;
 *             Shift held: delta * ENC_CW < 0 = left = leave dual keyboard, > 0 = right = enter
 *             (0: swallowed, no direction); both show the popup and open the hold window.
 *             The stock must neither send a CC nor draw its knob page over the popup (that page
 *             is drawn in FUN_08023718, which a swallowed event never reaches).
 *   main encoder: stock state 0, Shift not held and the stock's chord mode on (S[0] != 0) or
 *             dual keyboard on -> chord type -1 / +1 (ml3x_step in ml3x_chordsel.S: marker 'C',
 *             popup "Chord Type" / <name>), swallowed. Any other state -> the stock's. */
    .global ml3x_enc
    .thumb_func
ml3x_enc:
    push    {r0, r1, r2, r3, r4, r5, r6, lr}   /* 32 B, below the stock frame */
    mov     r4, r2                  /* the value first: the pad mode reset below uses r2 */
    mov     r3, r1                  /* id - 0xC: 0 = main encoder, 1..8 = knobs 1..8 */
    subs    r3, #0xC
    cmp     r3, #8
    bhi     9f                      /* any other control: stock, nothing touched */
    mov     r6, r3                  /* 0 = main encoder, 1..8 = knobs 1..8 */
    cmp     r6, #1
    bhi     2f                      /* the probe only for the main encoder and knob 1 (as cs9..cs13) */
    movs    r0, #TAG_ENC
    bl      ml3x_probe              /* black box (ml3x_diag.S): keeps r0-r3 and ip; may send a report */
2:
    bl      ml3x_st                 /* -> r0 = ST (zeroed on the first use) */
    mov     r5, r0
    cmp     r6, #0
    bne     4f
    b       ml3x_enc_main
4:
    /* ---- knobs 1..8 (cs14): only in the dual keyboard mode, never with Shift; after a step (any knob or the
     * main encoder) no further step for STEP_MS (one step per detent; the stock delivers several events per
     * detent), the popup follows every step. r4 = the event value, r5 = ST, r6 = 1..8. */
    bl      ml3x_mode              /* ST4 := FON iff the current program is user program 1 (S[1] == PROG_DUAL); -> Z = dual keyboard on; keeps r4-r6 */
    bne     9f
    b       ml3x_enc_knobs
9:
    b       ml3x_enc_pass2         /* not the dual keyboard mode: the stock's knob */
ml3x_enc_show:                        /* r1 = line 1, r2 = line 2, r5 = ST */
    bl      ml3x_popup               /* the stock's two-line popup: r1 = line 1, r2 = line 2 */
    bl      ml3x_tick                /* -> r0 = tick (ms) */
    ldr     r3, =HOLD_MS
    adds    r0, r3
    str     r0, [r5, #(POPEND - ST)] /* POPEND = tick + HOLD_MS (the H1 knob 1 Shift rule reads it) */
    subs    r0, r3                 /* the tick again */
    ldr     r3, =STEP_MS
    adds    r0, r3
    str     r0, [r5, #(STEPP - ST)] /* like knob 2: no further step until tick + STEP_MS */
ml3x_enc_ret1:                        /* swallowed: back to the caller as the stock's own epilogue would */
    add     sp, #(32 + 8)            /* our frame + the stock frame's padding: sp = the caller's saved r4 */
    pop     {r4, r5, r6, pc}         /* the stock epilogue: the caller's r4-r6, back to 0x080133E8 */
ml3x_enc_knobs:
    ldr     r3, =SHIFTP
    ldr     r3, [r3]
    lsls    r3, r3, #9              /* bit 22 -> N */
    bmi     8f                /* Shift held: the stock's Shift functions are switched off in this mode */
    cmp     r4, #0
    beq     8f                /* no direction */
    ldr     r3, =ENC_CW
    muls    r4, r3                 /* right = a positive value times ENC_CW */
    movs    r0, #1
    cmp     r4, #0                 /* movs has replaced the flags: test the direction again */
    bpl     1f
    rsbs    r0, r0, #0             /* left: -1 */
1:
    mov     r4, r0                 /* r4 = the step, +-1 */
    bl      ml3x_tick               /* -> r0 = tick (ms) */
    ldr     r3, [r5, #(STEPP - ST)]  /* tick + STEP_MS of the last step (any knob, the main encoder included) */
    cmp     r0, r3
    blo     8f                /* within STEP_MS of it: swallowed (the stock delivers several events per detent) */
    cmp     r6, #1
    beq     ml3x_k_tr1              /* too far for the beq below: a trampoline */
    cmp     r6, #2
    beq     ml3x_k_chord
    cmp     r6, #3
    beq     ml3x_k_inv
    cmp     r6, #4
    beq     ml3x_k_cnt
    cmp     r6, #5
    beq     ml3x_k_poct
    cmp     r6, #6
    beq     ml3x_k_koct
    cmp     r6, #7
    beq     ml3x_k_str1              /* knob 7 (mode): a trampoline, like knob 1's */
    cmp     r6, #8
    beq     ml3x_k_vel
8:
    b       ml3x_enc_ret1
ml3x_k_str1:
    b       ml3x_k_mode
ml3x_k_tr1:
    b       ml3x_k_tr
ml3x_k_chord:                          /* knob 2: the chord type (ml3x_step: marker 'C', popup, its own step window) */
    mov     r0, r4
    bl      ml3x_stepdo
    b       ml3x_enc_ret1
ml3x_k_inv:                            /* knob 3: the inversion, wraps 0..2 (the lowest n notes up an octave) */
    mov     r0, r4
    movs    r1, #0
    movs    r2, #INV_N
    movs    r3, #INV_MASK
    bl      ml3x_field
    mov     r1, r0
    movs    r0, #MARK_I
    ldr     r6, =str_inv
    lsls    r2, r1, #NAME_SHIFT
    ldr     r3, =INV_NAMES          /* one 4-byte entry per inversion */
    adds    r2, r3
    b       ml3x_kshow
ml3x_k_cnt:                            /* knob 4: how many notes a chord has, wraps CNT_MIN..CNT_MIN+3 */
    mov     r0, r4
    movs    r1, #CNT_FSHIFT
    movs    r2, #4
    movs    r3, #CNT_FIELD
    bl      ml3x_field
    adds    r0, #CNT_MIN
    adds    r1, r0, #0
    bl      ml3x_num
    mov     r2, r0
    movs    r0, #MARK_N
    ldr     r6, =str_cnt
    b       ml3x_kshow
ml3x_k_poct:                           /* knob 5: the pad octave -4..+4 */
    mov     r0, r5
    bl      ml3x_alloff             /* the sounding chords sit at the old octave: off with them */
    ldrb    r0, [r5, #(POCT - ST)]
    sxtb    r0, r0
    adds    r0, r0, r4
    movs    r1, #4
    rsbs    r1, r1, #0              /* -4 (was movs r1, #0 = 0: the low clamp never held) */
    movs    r2, #4
    bl      ml3x_clamp
    strb    r0, [r5, #(POCT - ST)]
    bl      ml3x_poct               /* r5 = ST -> r0 = ST_BUF, "+n" / "-n" (clobbers r0-r3: the marker is read again afterwards) */
    mov     r2, r0
    ldrb    r0, [r5, #(POCT - ST)]
    sxtb    r0, r0
    adds    r1, r0, #4              /* marker: the octave + 4 */
    movs    r0, #MARK_P
    ldr     r6, =str_poct
    b       ml3x_kshow
ml3x_k_koct:                           /* knob 6: the keyboard octave = the stock's Oct buttons (S[3]) */
    ldr     r0, =OBJ
    movs    r1, #0                  /* group 0 = keyboard octave */
    mov     r2, r4
    ldr     r3, =XPOSE
    blx     r3
    ldr     r1, =S3
    movs    r2, #0
    ldrsh   r1, [r1, r2]
    mov     r0, r1
    adds    r1, #4                  /* marker: the octave + 4 */
    bl      ml3x_num
    mov     r2, r0
    movs    r0, #MARK_K
    ldr     r6, =str_koct
    b       ml3x_kshow
ml3x_k_tr:                             /* knob 1: the transpose in semitones = the stock's Shift+Oct (S[2]), the pads' and the keyboard's together */
    ldr     r0, =OBJ
    movs    r1, #1                  /* group 1 = transpose */
    mov     r2, r4
    ldr     r3, =XPOSE
    blx     r3
    mov     r0, r5
    bl      ml3x_alloff             /* the sounding chords sit at the old transpose: off with them */
    ldr     r1, =S2
    movs    r2, #0
    ldrsh   r1, [r1, r2]
    mov     r0, r1
    adds    r1, #12                 /* marker: the transpose + 12 */
    bl      ml3x_num
    mov     r2, r0
    movs    r0, #MARK_T
    ldr     r6, =str_tr
    b       ml3x_kshow
ml3x_k_vel:                            /* knob 8: the velocity every pad note goes out with, VEL_MIN..VEL_MAX */
    ldrb    r0, [r5, #(VEL - ST)]
    adds    r0, r0, r4
    movs    r1, #VEL_MIN
    movs    r2, #VEL_MAX
    bl      ml3x_clamp
    strb    r0, [r5, #(VEL - ST)]
    adds    r1, r0, #0
    bl      ml3x_num
    mov     r2, r0
    movs    r0, #MARK_V
    ldr     r6, =str_vel
    b       ml3x_kshow
ml3x_k_mode:                            /* knob 7: the scale mode = PACK bits 4..6, 0..MODE_N-1 (0 = the chord type's own scale) */
    mov     r0, r5
    bl      ml3x_alloff             /* the sounding chords sit on the old scale: off with them */
    mov     r0, r4
    movs    r1, #MODE_SHIFT
    movs    r2, #MODE_N
    movs    r3, #MODE_FIELD
    bl      ml3x_field               /* -> the mode (clobbers r1-r3) */
    adds    r1, r0, #0               /* the marker's value = the mode */
    movs    r3, #MODE_NAME_LEN
    muls    r0, r3                  /* one fixed-width entry per mode */
    mov     r2, r0
    ldr     r3, =ml3x_mode_names
    adds    r2, r3                  /* -> the name */
    movs    r0, #MARK_S
    ldr     r6, =str_mode
    b       ml3x_kshow
ml3x_kshow:                            /* r0 = marker letter, r1 = marker value, r2 = line 2, r6 = line 1, r5 = ST */
    bl      ml3x_mark
    mov     r1, r6
    b       ml3x_enc_show
ml3x_enc_main:                       /* ---- main encoder: chord type */
    bl      ml3x_mode              /* -> Z = dual keyboard on; keeps r4 / r6 */
    ldr     r3, =S29
    ldrh    r3, [r3]
    cmp     r3, #0
    bne     7f               /* not the normal screen state: the stock's */
    ldr     r3, =SHIFTP
    ldr     r3, [r3]
    lsls    r3, r3, #9               /* bit 22 -> N */
    bmi     7f               /* Shift held: the stock's Shift functions keep the main encoder */
    ldr     r3, =S0
    movs    r2, #0
    ldrsh   r3, [r3, r2]             /* v6-M has no ldrsh with an immediate offset: a zero register instead */
    cmp     r3, #0
        bne     ml3x_enc_ctype           /* the stock's chord mode is on */
    ldr     r1, [r5, #(ST4 - ST)]
    ldr     r3, =FON
    cmp     r1, r3
    bne     7f               /* neither chord mode nor dual keyboard: the stock's main encoder */
ml3x_enc_ctype:
    bl      ml3x_tick                /* -> r0 = tick (ms); keeps r4 / r5 */
    ldr     r3, [r5, #(STEPP - ST)]  /* tick + STEP_MS of the last chord step */
    cmp     r0, r3
    blo     8f                  /* within STEP_MS of the last step: swallowed, whichever way it turns (the stock: 4 events in 70 ms) */
    cmp     r4, #0
    beq     8f                  /* no direction: nothing to choose (nothing for the stock either) */
    movs    r0, #1
    cmp     r4, #0                  /* movs has replaced the flags: test the direction again */
    bpl     ml3x_enc_dir
    rsbs    r0, r0, #0               /* left: -1 */
ml3x_enc_dir:
    ldr     r3, =ENC_CW
    muls    r0, r3
    bl      ml3x_stepdo              /* chord type +-1: B[0x22] + B[], marker 'C', popup "Chord Type" / name, step window */
    b       ml3x_enc_ret1            /* swallowed (also when a sounding note made ml3x_step wait) */
7:
    b       ml3x_enc_pass2
8:
    b       ml3x_enc_ret1
ml3x_stepdo:                          /* r0 = +-1, r5 = ST: the chord step (ml3x_step) and its window; keeps r4 / r6 */
    push    {r1, r2, r3, lr}         /* 16 B: two bl follow, lr is ours to keep */
    bl      ml3x_step                /* marker 'C', popup "Chord Type" / the name; nothing done while a keyboard note sounds */
    bl      ml3x_tick
    ldr     r3, =STEP_MS
    adds    r0, r3
    str     r0, [r5, #(STEPP - ST)]  /* until then no further chord step (the stock: 4 events in 70 ms) */
    pop     {r1, r2, r3}
    pop     {r3}                    /* the caller's lr */
    mov     lr, r3
    bx      lr
ml3x_enc_pass2:                      /* back into the stock code with its frame and r0-r3 exactly as they were at the hook */
    pop     {r0, r1, r2, r3}
    mov     r12, r3                  /* the caller's r3 via ip (dead at the continuation: the stock overwrites it before its first read) */
    pop     {r4, r5, r6}
    pop     {r3}                     /* the saved hook lr (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    mov     r3, r12                  /* r3 = the caller's r3 again, not the continuation address (emu_cs2 part A caught that) */
ml3x_enc_pass:
    movs    r4, r0                   /* the two replaced instructions */
    movs    r6, r1
    bx      lr                       /* -> 0x080132F4 */
ml3x_p_enc:
    .ltorg
/* ================================================================== */
/* H2. cs14: the dual keyboard mode follows the current program (PROG = S[1] == PROG_DUAL); this hook refreshes
 * the mode flag on every button event and switches every sounding chord off when the mode was left (the pad
 * releases then belong to the stock again, which never saw those Note Ons). In the mode the hold button
 * (id HOLD_ID) has no function: its events are swallowed (object[0xD] = state written as the stock does).
 * Every other button -- Oct+/-, Shift+Oct+/- (the stock's keyboard octave and transpose; the knobs 6 / 7 do
 * the same) -- is the stock's, untouched. Without the mode nothing is touched at all.
 * Entered by `bl` from 0x0801D8F0, right after the stock prologue of the raw
 * button layer FUN_0801D8EC (`push {r4,r5,r6,lr} ; sub sp,#8`, 24 B): sp = entry - 24
 * with the caller's r4-r6 at [sp+8..16] and its return address at [sp+20], lr =
 * 0x0801D8F3. r0 = button object (id byte at +4), r1 = state (1 press / 2 release).
 * The two replaced instructions (movs r4,r0 ; movs r6,r1) are re-executed on the pass
 * path, which goes back to 0x0801D8F4 with `bx lr`. A swallowed event returns to the
 * caller with sp = entry: the stock frame is dropped (r4-r6 were never changed). */
    .global ml3x_btn
    .thumb_func
ml3x_btn:
    ldr     r2, =DIAG               /* touch: the body was reached (a later record shows tag 0x20) */
    movs    r3, #TAG_BTN
    strb    r3, [r2, #(TAG - DIAG)]
    push    {r0, r1, r2, r3, r4, lr}   /* 24 B: sp stays 0 mod 8 across the call; r0 / r1 are the stock's inputs, lr the way back to its continuation */
    bl      ml3x_st                 /* the state block exists before its flag is read (cs14: the mode follows the program from the first event on) */
    pop     {r0, r1, r2, r3, r4}
    pop     {r3}                    /* the hook's lr again (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    push    {r0, r1, r2, lr}        /* 16 B (sp 0 mod 8: a call follows): r0 / r1 are the stock's inputs, lr the way back to its continuation */
    bl      ml3x_mode                 /* the flag follows the current program (leaving the mode: every sounding chord note off, the stock's pad mode back) */
    pop     {r0, r1, r2}
    pop     {r3}                    /* the hook's lr again (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    ldr     r2, =FON
    ldr     r3, =ST4
    ldr     r3, [r3]
    cmp     r3, r2
    bne     ml3x_btn_pass           /* not the dual keyboard mode: the stock's */
    ldrb    r2, [r0, #4]
    cmp     r2, #HOLD_ID
    bne     ml3x_btn_pass           /* every button but hold: the stock's */
    push    {r0, r1, r2, r3, r4, r5, r6, lr}   /* 32 B, below the stock frame */
    movs    r0, #TAG_BTN_DUAL
    bl      ml3x_probe              /* black box: keeps r0-r3 and ip */
    b       ml3x_btn_swall
ml3x_btn_swall:
    ldr     r0, [sp]                /* object */
    ldr     r1, [sp, #4]            /* state */
    strb    r1, [r0, #13]           /* what the stock does last: object[0xD] = state */
    add     sp, #12                 /* skip the saved r0-r2: [sp] = saved r3 */
    pop     {r3, r4, r5, r6}        /* the caller's values again (v6-M pops low registers only) */
    add     sp, #4                  /* skip the saved lr: [sp] = the stock frame */
    ldr     r3, [sp, #20]           /* the caller's return address, as the stock epilogue takes it */
    add     sp, #24                 /* drop the stock frame: sp = entry */
    bx      r3
ml3x_btn_pass:
    movs    r4, r0                  /* the two replaced instructions */
    movs    r6, r1
    bx      lr                      /* -> 0x0801D8F4 */
ml3x_p_btn:
    .ltorg
/* ================================================================== */
/* H6 (cs14). The stock's Shift+pad handler FUN_08024B20(self, id, value): reached from the control
 * dispatcher FUN_08012420 when Shift is held and a pad 0x1E..0x25 comes (jump table 0x08034544:
 * pad 1 arpeggiator on/off + its edit mode, pad 2 pad bank, pad 3 the program switch, pads 4-8
 * transport / tap tempo). In the dual keyboard mode every one of them is switched off -- the arpeggiator
 * pages drew their popups over ours -- except pad 3: the program switch is how the mode itself is left.
 * Entered by `bl` from 0x08024B2A, which replaces `ldrb r0,[r0,#0x13] ; cmp r0,#0`, after the stock
 * prologue `push {r4-r7,lr} ; sub sp,#0x2C` (64 B): sp = entry - 64, the caller's return address at
 * [sp+60], lr = 0x08024B2F. r0 = self (0x2000510C), r1 = id, r2 = value (the stock has copied them
 * to r6 / r5 / r4 already). Swallowed = the stock's own "handled" return: r0 = 1, sp = entry. */
    .global ml3x_spad
    .thumb_func
ml3x_spad:
    push    {r0, r1, r2, r3, r4, lr}   /* 24 B: sp 0 (mod 8) at the hook and a call follows */
    bl      ml3x_mode                 /* the flag follows the program here too (ST4 alone is stale after a program switch) */
    pop     {r0, r1, r2, r3, r4}      /* -> Z = the dual keyboard mode on */
    beq     1f                        /* on: only pad 3 goes through */
    b       ml3x_spad_pass            /* not the dual keyboard mode: the stock's */
1:
    cmp     r1, #PAD_PROG
    beq     ml3x_spad_pass            /* Shift+pad 3 = the program switch: the stock's, always */
    add     sp, #4                  /* the saved lr: our frame gone, [sp] = the stock's frame (44 B of locals on top) */
    add     sp, #44                 /* the stock's own `add sp,#0x2C`: past the locals */
    pop     {r4, r5, r6, r7}        /* the caller's values again, as the stock epilogue's pop {r4-r7,pc} would */
    pop     {r3}                    /* the caller's return address (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3                  /* sp = the function entry again */
    movs    r0, #1                  /* handled, as the stock returns after a Shift+pad */
    bx      lr
ml3x_spad_pass:
    pop     {r3}                    /* our frame gone: sp = the stock's again; r3 / lr now hold the bl's return address (0x08024B2F) until
                                     * the stock's own epilogue pops pc: the stock continuation never reads its old r3 / lr (v6-M: a pop
                                     * without pc takes low registers only) */
    mov     lr, r3
    ldrb    r0, [r0, #0x13]        /* the two replaced instructions */
    cmp     r0, #0
    bx      lr                      /* -> 0x08024B2E */
ml3x_p_spad:
    .ltorg
/* ================================================================== */
/* ml3x_poct: r5 = ST -> r0 = ST_BUF, holding the pad octave as "+n" / "-n" + NUL (line 2 of
 * two popups). POCT is -4..+4: one digit. Clobbers r0-r3. */
    .thumb_func
ml3x_poct:
    ldrb    r0, [r5, #(POCT - ST)]
    sxtb    r0, r0
    mov     r1, r5
    adds    r1, #(ST_BUF - ST)
    movs    r2, #0x2B               /* '+' */
    cmp     r0, #0
    bge     ml3x_poct_sign
    movs    r2, #0x2D               /* '-' */
    rsbs    r0, r0, #0
ml3x_poct_sign:
    strb    r2, [r1]
    adds    r0, #0x30               /* '0' */
    strb    r0, [r1, #1]
    movs    r0, #0
    strb    r0, [r1, #2]
    mov     r0, r1
    bx      lr
/* ================================================================== */
/* H3. Entered by `bl` from 0x080130D8, right after the stock prologue of the pad
 * dispatcher FUN_080130D4 (`push {r4,r5,r6,lr} ; sub sp,#8`, 24 B): sp = entry - 24,
 * the caller's return address at [sp+20], lr = 0x080130DD.
 * r1 = event {u8 type; u16 id at +2; s16 value at +4}. Type 0 = value
 * (0 = Note Offs, the stock's own reading in its non-LED branches), 1 = release,
 * 3 = pressure. Returns 1 like the stock does after dispatching a pad (straight to
 * the caller, the stock frame dropped). The event stays in r6: the stock call
 * (PADREL) keeps r4-r11 only, as any stock function does. */
    .global ml3x_pad
    .thumb_func
ml3x_pad:
    ldr     r2, =DIAG               /* touch (tag 0x30) */
    movs    r3, #TAG_PAD
    strb    r3, [r2, #(TAG - DIAG)]
    push    {r0, r1, r2, r3, r4, lr}   /* 24 B: sp stays 0 mod 8 across the call; r0 / r1 = controller / event, lr the way back to the stock */
    bl      ml3x_st                 /* the state block exists before its flag is read (cs14: pads may come before any knob) */
    pop     {r0, r1, r2, r3, r4}
    pop     {r3}                    /* the hook's lr again (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    push    {r0, r1, r2, lr}        /* 16 B (sp 0 mod 8: a call follows): r0 / r1 are the stock's inputs, lr the way back to its continuation */
    bl      ml3x_mode                 /* the flag follows the current program (leaving the mode: every sounding chord note off, the stock's pad mode back) */
    pop     {r0, r1, r2}
    pop     {r3}                    /* the hook's lr again (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    ldr     r2, =FON
    ldr     r3, =ST4
    ldr     r3, [r3]
    cmp     r3, r2
    bne     ml3x_pad_pass
    ldr     r3, =S29
    ldrh    r3, [r3]
    cmp     r3, #0
    bne     ml3x_pad_pass           /* any other pad mode: stock */
    ldrb    r2, [r1]                /* type */
    cmp     r2, #3
    bhi     ml3x_pad_pass
    cmp     r2, #2
    beq     ml3x_pad_pass
    ldrh    r3, [r1, #2]            /* id */
    subs    r3, #PAD_ID0            /* pad index 0..PADLAST (the stock's ids PAD_ID0..) */
    cmp     r3, #PADLAST
    bhi     ml3x_pad_pass           /* not a pad: stock */
    push    {r1, r2, r3, r4, r5, r6, r7, lr}   /* 32 B, below the stock frame */
    mov     r6, r1                  /* the event */
    movs    r0, #TAG_PAD_DUAL
    bl      ml3x_probe              /* black box: keeps r0-r3 and ip; lr is on our stack; may send a report */
    movs    r4, r3                  /* pad index */
    movs    r2, #4
    ldrsh   r2, [r6, r2]            /* value */
    ldrb    r3, [r6]                /* type */
    cmp     r3, #0
    bne     ml3x_pad_t13            /* 1 = release, 3 = pressure */
    cmp     r2, #0
    beq     ml3x_pad_rel            /* type 0 with value 0 = release too */
ml3x_pad_press:                         /* type 0 with a value: what the stock value handler does first */
    str     r2, [sp]                /* FUN_0800A7EC uses r0-r3 as scratch */
    ldr     r0, =KCTRL + KCTRL_PLAY
    mov     r1, r4
    adds    r1, #PAD_ID0            /* the pad's id */
    ldr     r3, =PADREL
    blx     r3                      /* FUN_0800A7EC(KCTRL + KCTRL_PLAY, id) */
    bl      ml3x_off1               /* in case this pad is still sounding */
    ldr     r5, =ST
    movs    r1, #1
    lsls    r1, r4
    ldrb    r0, [r5, #(HELD - ST)]
    orrs    r0, r1
    strb    r0, [r5, #(HELD - ST)]            /* held |= bit */
    movs    r3, #1
    bl      ml3x_held               /* the stock's "pad held" bit too: its LED refresh skips such a pad */
    movs    r3, #1
    bl      ml3x_padled             /* the stock's pressed colour, bright */
        /* pad 8 (index PADLAST) is pad 1 an octave up: ml3x_chord reads it as degree 7 */
    mov     r0, r4
    ldr     r1, =VEL                /* the pad velocity (knob 8), not the event's value */
    ldrb    r1, [r1]
    bl      ml3x_chord
    b       ml3x_pad_ret
ml3x_pad_ret:
    movs    r0, #1
    add     sp, #12                 /* skip the saved r1-r3: [sp] = saved r4 */
    pop     {r4, r5, r6, r7}
    add     sp, #4                  /* skip the saved lr: [sp] = the stock frame */
    ldr     r3, [sp, #20]           /* the caller's return address, as the stock epilogue takes it */
    add     sp, #24                 /* drop the stock frame: sp = entry */
    bx      r3
ml3x_pad_t13:                           /* type 1 = release event, 3 = pressure (swallowed, nothing sent) */
    ldrb    r3, [r6]                /* type */
    cmp     r3, #3
    beq     ml3x_pad_ret              /* pressure: swallowed, nothing sent */
ml3x_pad_rel:                           /* release: only a pad this mode pressed; any other pad (down before the mode
                                         * was entered) is the stock's, which has its Note Off -- and its bookkeeping */
    ldr     r5, =ST
    movs    r1, #1
    lsls    r1, r4
    ldrb    r0, [r5, #(HELD - ST)]
    ands    r0, r1
    beq     ml3x_pad_pass2
    ldrb    r3, [r6]                /* type */
    cmp     r3, #0
    bne     ml3x_pad_rel_go         /* a release event has no value bookkeeping in the stock */
    ldr     r0, =KCTRL + KCTRL_PLAY
    mov     r1, r4
    adds    r1, #PAD_ID0
    ldr     r3, =PADREL
    blx     r3                      /* FUN_0800A7EC(KCTRL + KCTRL_PLAY, id), as the stock value handler does first */
ml3x_pad_rel_go:
    bl      ml3x_rel                /* Note Offs, held bit, stock held bit, LED off */
    b       ml3x_pad_ret
ml3x_pad_pass2:                         /* back into the stock code with its frame and every register as the stock left them at the hook */
    add     sp, #4                  /* the saved r1: its slot holds the value by now */
    pop     {r2, r3}                /* r2 / r3 as they were */
    mov     r1, r6                  /* the event again (r6 is restored next) */
    pop     {r4, r5, r6, r7}        /* the stock's r4-r7 */
    pop     {r2}                    /* the slot pushed as lr = 0x080130DD (v6-M cannot pop lr) */
    mov     lr, r2
    ldr     r0, =KCTRL              /* the dispatcher's own r0 (the hook is entered with it) */
    b       ml3x_pad_pass
ml3x_pad_pass:
    movs    r4, r1                  /* the two replaced instructions */
    movs    r1, #0x29
    bx      lr                      /* -> 0x080130DC */
/* ================================================================== */
/* H5. Entered by `bl` from 0x0800E288, right after the stock prologue of the play
 * engine FUN_0800E284 (`push {r4-r7,lr} ; mov lr,r11 ; mov r7,r10`, 20 B): sp =
 * entry - 20 = 4 (mod 8), the caller's r4-r7 at [sp..sp+12] and its return address at
 * [sp+16], lr = 0x0800E28D. r0, r1 = arguments. The bl replaced `mov r7,r10` and
 * `mov r6,r9`; the stock goes on at 0x0800E28C (`mov r5,r8`). Dual: chord mode S[0] is
 * 0 for the duration of the stock engine, so every key plays a single note; restored
 * afterwards.
 * The stock engine does not return through lr: its epilogue is
 * `add sp,#0x64 ; pop {r4-r7} ; mov r8-r11,r4-r7 ; pop {r4,r5,r6,r7,pc}`, i.e. it
 * takes r4-r7 and its return address from the frame its prologue pushed and it needs
 * lr = r11 there (its `mov lr,r11`). So the dual path builds exactly that frame below
 * the real one, after a 4 B padding word (holding the saved S[0]) so that the body
 * starts at sp = 4 (mod 8) like the stock body, with our own address as the return
 * address. The real frame is left as it is. */
    .global ml3x_play
    .thumb_func
ml3x_play:
    ldr     r2, =DIAG               /* touch (tag 0x40) */
    movs    r3, #TAG_PLAY
    strb    r3, [r2, #(TAG - DIAG)]
    ldr     r2, =FON
    ldr     r3, =ST4
    ldr     r3, [r3]
    cmp     r3, r2
    bne     ml3x_play_pass
    ldr     r3, =S0
    ldrh    r2, [r3]
    push    {r0, r1, r2, r3, lr}    /* 20 B: sp = 0 (mod 8) for the probe; the r2 slot = saved S[0] */
    movs    r2, #0
    strh    r2, [r3]
    movs    r0, #TAG_PLAY_DUAL
    bl      ml3x_probe              /* black box: keeps r0-r3 and ip; lr is on our stack; may send a report */
    pop     {r0, r1, r2, r3}        /* r2 = saved S[0] again */
    pop     {r3}
    mov     lr, r3
    ldr     r3, =ml3x_play_ret + 1
    mov     lr, r3
    sub     sp, #4                  /* padding: the body must start at sp = 4 (mod 8), like the stock body */
    str     r2, [sp]                /* saved S[0] */
    push    {r4, r5, r6, r7, lr}    /* the stock prologue's push; return address = ours */
    mov     r7, r10                 /* the stock prologue's instructions our bl replaced: */
    mov     r6, r9                  /*   mov r7,r10 (0x0800E288), mov r6,r9 (0x0800E28A) */
    mov     lr, r11                 /*   and its `mov lr,r11` (0x0800E286) */
    ldr     r3, =PLAY_BODY
    bx      r3
    .thumb_func
ml3x_play_ret:                      /* the stock epilogue's last pop lands here: sp = the padding word,
                                     * r4-r11 = the caller's, r0 = engine result */
    ldr     r2, [sp]                /* saved S[0] */
    ldr     r3, =S0
    strh    r2, [r3]                /* S[0] back */
    ldr     r3, [sp, #20]           /* the caller's return address (the real frame's lr slot) */
    add     sp, #24                 /* padding + the real frame: sp = entry */
    bx      r3
ml3x_play_pass:
    mov     r7, r10                 /* the two replaced instructions */
    mov     r6, r9
    ldr     r3, =PLAY_BODY
    mov     lr, r11                 /* the stock prologue's `mov lr,r11`, overwritten by our bl */
    bx      r3
/* ================================================================== */
/* ml3x_ano: All Notes Off (CC 123) on the keyboard channel C[0]&0xF. */
    .thumb_func
ml3x_ano:
    push    {r4, lr}
    ldr     r0, =C0
    ldrh    r0, [r0]
    movs    r1, #0xF
    ands    r0, r1
    movs    r1, #0xB0
    orrs    r0, r1
    movs    r1, #123
    movs    r2, #0
    bl      ml3x_tx
    pop     {r4, pc}
/* ================================================================== */
/* ml3x_held: r4 = pad index, r3 = 1 set / 0 clear, in the stock's own "pad held" bits: two bytes at
 * KCTRL + KCTRL_HELD, bit (index & 7) of byte (index >> 3), index = id - 0x1A = r4 + PAD_IDX0
 * (what FUN_0801288C does at the end of a press). Its LED refresh FUN_0800E9E8 -- run by every
 * value event, keys included -- resets only the pads whose bit is clear, so a pad that is down in
 * dual keyboard mode must have it. Keeps r4-r7. */
    .thumb_func
ml3x_held:
    adds    r2, r4, #PAD_IDX0       /* index */
    ldr     r0, =KCTRL + KCTRL_HELD
    lsrs    r1, r2, #3              /* 0 / 1: the byte */
    adds    r0, r0, r1
    movs    r1, #7
    ands    r1, r2                  /* the bit number */
    movs    r2, #1
    lsls    r2, r1                  /* the bit mask */
    movs    r1, #0
    ldrsb   r1, [r0, r1]            /* v6-M has no ldrsb with an immediate offset: a zero register instead */
    cmp     r3, #0
    beq     ml3x_held_clr
    orrs    r1, r2
    b       ml3x_held_str
ml3x_held_clr:
    bics    r1, r2
ml3x_held_str:
    strb    r1, [r0]
    bx      lr
/* ================================================================== */
/* ml3x_padled: r4 = pad index, r3 = 1 pressed / 0 released -> that pad's LED, the stock's way
 * for a pad in its pad mode 0 (FUN_08023718 pad branch): colour = FUN_0800D07C(rgb, KCTRL,
 * index, k) with index = id - 0x1A, pressed = each component << LED_PRESS_MUL, then
 * FUN_0800E954(KCTRL + KCTRL_LED, index, &rgb). FUN_0800D07C writes 3 bytes. Keeps r4-r7. */
    .thumb_func
ml3x_padled:
    push    {r5, lr}
    sub     sp, #16                 /* [sp..2] colour, [sp+4] k: 24 B -> sp stays 0 (mod 8) for the stock calls */
    str     r3, [sp, #4]
    adds    r5, r4, #PAD_IDX0       /* LED index = id - 0x1A */
    ldr     r3, =LEDLOOKUP
    mov     r12, r3                 /* the function goes to ip: r3 is the argument k */
    mov     r2, r5                  /* index */
    ldr     r1, =KCTRL              /* controller */
    mov     r0, sp                  /* rgb */
    ldr     r3, [sp, #4]            /* k */
    blx     r12                     /* FUN_0800D07C(rgb, KCTRL, index, k) */
    ldr     r3, [sp, #4]
    cmp     r3, #1
    bne     ml3x_padled_set
    mov     r0, sp                  /* pressed: each component << LED_PRESS_MUL (no sp-relative byte access on v6-M) */
    ldrb    r1, [r0]
    lsls    r1, r1, #LED_PRESS_MUL
    strb    r1, [r0]
    ldrb    r1, [r0, #1]
    lsls    r1, r1, #LED_PRESS_MUL
    strb    r1, [r0, #1]
    ldrb    r1, [r0, #2]
    lsls    r1, r1, #LED_PRESS_MUL
    strb    r1, [r0, #2]
ml3x_padled_set:
    ldr     r0, =KCTRL + KCTRL_LED
    mov     r1, r5
    mov     r2, sp
    ldr     r3, =LEDSETF
    blx     r3                      /* FUN_0800E954(KCTRL + KCTRL_LED, index, &rgb) */
    add     sp, #16
    pop     {r5, pc}
/* ================================================================== */
/* ml3x_off1: r4 = pad index. Note Off for everything this pad sent, count = 0. */
    .thumb_func
ml3x_off1:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4
    str     r4, [sp]                /* index */
    ldr     r1, =CNT
    ldrb    r6, [r1, r4]            /* note count (byte array: offset = index) */
    lsls    r0, r4, #3
    ldr     r1, =NOTES
    adds     r4, r1, r0              /* row */
    ldr     r0, =C0
    ldrh    r0, [r0]
    movs    r1, #0xF
    ands     r0, r1
    movs    r1, #0x80
    orrs     r0, r1
    mov     r5, r0                  /* Note Off status */
    movs    r7, #0
ml3x_off1_loop:
    cmp     r7, r6
    bhs     ml3x_off1_done
    ldrb    r1, [r4, r7]
    mov     r0, r5
    movs    r2, #0
    bl      ml3x_tx
    adds    r7, #1
    b       ml3x_off1_loop
ml3x_off1_done:
    ldr     r0, [sp]
    ldr     r1, =CNT
    movs    r2, #0
    strb    r2, [r1, r0]
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}
/* ================================================================== */
/* ml3x_rel: r4 = pad index. Note Offs, held bit, the stock's held bit, LED off (released colour). */
    .thumb_func
ml3x_rel:
    push    {r5, r6, r7, lr}
    bl      ml3x_off1
    ldr     r5, =ST
    movs    r1, #1
    lsls    r1, r4
    ldrb    r0, [r5, #(HELD - ST)]
    bics    r0, r1
    strb    r0, [r5, #(HELD - ST)]
    movs    r3, #0
    bl      ml3x_held
    movs    r3, #0
    bl      ml3x_padled
    pop     {r5, r6, r7, pc}
/* ================================================================== */
/* ml3x_alloff: every pad released (used when the mode / the octave changes). */
    .thumb_func
ml3x_alloff:
    push    {r4, r5, r6, lr}
    movs    r4, #0
ml3x_alloff_loop:
    bl      ml3x_rel
    adds    r4, #1
    cmp     r4, #PAD_N
    blo     ml3x_alloff_loop
    pop     {r4, r5, r6, pc}
/* ================================================================== */
/* ml3x_popup: r1 = line 1, r2 = line 2 -> the stock's two-line popup
 * FUN_08021624(disp, line1, line2, 1) on the control centre display (DISP). Keeps r4-r7
 * (r1 too: pushed back). The only place our code calls the stock popup: the H1 / H2 hooks
 * and cs1's chord type selection come here. */
    .global ml3x_popup
    .thumb_func
ml3x_popup:
    push    {r1, lr}
    ldr     r0, =DISP
    ldr     r3, =POPUP2
    mov     r12, r3                 /* the function address: r3 is the 4th argument */
    movs    r3, #1
    blx     r12
    pop     {r1, pc}
/* ml3x_tick: -> r0 = the stock's system tick in ms, read through TICKP the way the black
 * box reads it (ml3x_diag.S ml3x_report); -1 while the pointer is not installed, so that
 * no hold window can open (POPEND = -1 + HOLD_MS is never above the tick then). */
    .global ml3x_tick
    .thumb_func
ml3x_tick:
    ldr     r3, =TICKP
    ldr     r3, [r3]
    cmp     r3, #0
    beq     ml3x_tick_none
    bx      r3                      /* tail call: the getter returns straight to our caller */
ml3x_tick_none:
    movs    r0, #1
    rsbs    r0, r0, #0              /* -1 */
    bx      lr
ml3x_p_shared:
    .ltorg              /* one pool for ml3x_pad .. ml3x_tick */
/* ---- second code section, .text.ml3x_chord (page 111, after the black box: the
 * page 110 tail is too small for the whole module; a bl reaches either way, a short
 * b does not -- ml3x_put ends with `b ml3x_tx`, so ml3x_tx lives here too) ---- */
    .section .text.ml3x_chord, "ax"
/* ================================================================== */
/* ml3x_tx: r0 = status, r1 = data1, r2 = data2 -> stock MIDI send. Keeps r4-r7.
 * Also used by the black box (ml3x_diag.S) for its reports. */
    .global ml3x_tx
    .thumb_func
ml3x_tx:
    push    {r1, r2, r3, lr}
    mov     r3, sp                  /* no sp-relative byte store on v6-M */
    strb    r0, [r3]
    strb    r1, [r3, #1]
    strb    r2, [r3, #2]
    ldr     r0, =MGRLIT
    ldr     r0, [r0]
    ldr     r0, [r0, #0x20]
    mov     r1, r3
    ldr     r3, =MIDSEND
    blx     r3
    pop     {r1, r2, r3, pc}
/* ================================================================== */
/* ml3x_chord: r0 = pad index 0..6, r1 = velocity. Builds the chord, stores the
 * notes in the pad's row and sends them. Frame: [0] base/root, [4] k / i,
 * [8] notes left, [12] scale pointer (diatonic) or root offset (parallel). */
    .global ml3x_chord
    .thumb_func
ml3x_chord:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #20                 /* 5 pushed registers + 20: sp stays 0 (mod 8) for the stock send; [16] = the pad index */
    mov     r4, r0
    mov     r7, r1                  /* velocity */
    ldr     r5, =ST
    ldrb    r0, [r5, #(POCT - ST)]
    sxtb    r0, r0
    lsls    r1, r0, #2
    lsls    r0, r0, #3
    adds    r0, r1                  /* 12 * pad octave */
    adds    r0, #48
    ldr     r1, =S2                 /* + the stock transpose S[2] (knob 1 / hold + Oct+/-: pads and keyboard together) */
    movs    r2, #0
    ldrsh   r1, [r1, r2]
        adds    r0, r1                  /* + the stock transpose */
    str     r0, [sp]                /* = base: pads and keyboard share the stock transpose, there is no key of the pads' own */
    cmp     r4, #PADLAST
    bne     1f
    movs    r2, #0                  /* pad 8: offset 0 (it is degree 1, an octave up: +12 below) */
    str     r2, [sp, #12]
    b       2f
1:
    ldr     r2, =MAJROOT
    ldrb    r2, [r2, r4]
    str     r2, [sp, #12]
2:
    str     r4, [sp, #16]           /* the pad index kept: r4 becomes the Note On status below (the pad 8 test in ml3x_chord_par) */
    str     r4, [sp, #4]            /* k = index */
    lsls    r0, r4, #3
    ldr     r1, =NOTES
    adds     r5, r1, r0              /* row */
    ldr     r1, =CNT
    adds     r6, r1, r4              /* &count[index] */
    ldr     r1, =C0
    ldrh    r1, [r1]
    movs    r2, #0xF
    ands     r1, r2
    movs    r2, #0x90
    orrs     r2, r1
    mov     r4, r2                  /* Note On status */
    ldr     r1, =B22
    movs r2, #0
    ldrsh r1, [r1, r2]
    subs    r1, #3
    cmp     r1, #9
    bhi     ml3x_chord_par
    ldr     r2, =MINORTAB
    ldrb    r2, [r2, r1]
    lsls    r2, r2, #3
    ldr     r3, =SCALES
    adds     r3, r2
    str     r3, [sp, #12]           /* scale */
    ldr     r1, =PACK               /* (cs16) a scale mode chosen at knob 7: its scale instead of the chord type's */
    ldrb    r0, [r1]
    lsrs    r0, #MODE_SHIFT         /* -> the mode 0..MODE_N-1 (bit 7 of PACK stays 0) */
    beq     3f
    movs    r1, #MODE_SCALE_W
    muls    r0, r1                  /* MODE_SCALE_W bytes per entry of the table */
    ldr     r3, =ml3x_mode_scales
    adds    r3, r3, r0
    str     r3, [sp, #12]           /* scale */
3:
    movs     r3, #7                  /* at most 7 notes */
    b       ml3x_chord_cnt
ml3x_chord_par:
    ldr     r0, [sp]
    ldr     r1, [sp, #12]
    adds    r0, r1
    ldr     r2, [sp, #16]
    cmp     r2, #PADLAST             /* (was cmp r4: the status byte by then = +12 only on channel 7) */
    bne     1f
    adds    r0, #12                 /* pad 8: the same chord an octave up */
1:
    str     r0, [sp]                /* root = base + degree */
    movs     r1, #1
    str     r1, [sp, #4]            /* i = 1 */
    movs     r3, #8                  /* at most 8 notes */
ml3x_chord_cnt:
    ldr     r1, =B0
    movs r2, #0
    ldrsh r2, [r1, r2]
    cmp     r2, #0
    bge     ml3x_chord_c1
    movs    r2, #0
ml3x_chord_c1:
    cmp     r2, r3
    bls     ml3x_chord_c2
    mov     r2, r3
ml3x_chord_c2:
    str     r2, [sp, #8]
    ldr     r1, [sp, #12]
    cmp     r1, #0x80
    bhs     ml3x_chord_dl          /* pointer: diatonic */
ml3x_chord_pl:                      /* parallel: note = root + B[i] */
    ldr     r3, [sp, #8]
    ldr     r2, [sp, #4]
    cmp     r2, r3
    bhi     ml3x_chord_done
    ldr     r1, =B0
    lsls    r0, r2, #1
    ldrsh   r0, [r1, r0]
    ldr     r1, [sp]
    adds     r0, r1
    bl      ml3x_put
    ldr     r2, [sp, #4]
    adds    r2, #1
    str     r2, [sp, #4]
    b       ml3x_chord_pl
ml3x_chord_dl:                      /* diatonic: note = base + scale[(k mod 7)] + 12*(k div 7) */
    ldr     r3, [sp, #8]
    cmp     r3, #0
    beq     ml3x_chord_done
    ldr     r2, [sp, #4]
    movs    r1, #0
ml3x_chord_w:
    cmp     r2, #7
    blo     ml3x_chord_h
    subs    r2, #7
    adds    r1, #12
    b       ml3x_chord_w
ml3x_chord_h:
    ldr     r3, [sp, #12]
    ldrb    r0, [r3, r2]
    adds     r0, r1
    ldr     r1, [sp]
    adds     r0, r1
    bl      ml3x_put
    ldr     r2, [sp, #4]
    adds    r2, #2
    str     r2, [sp, #4]
    ldr     r3, [sp, #8]
    subs    r3, #1
    str     r3, [sp, #8]
    b       ml3x_chord_dl
ml3x_chord_done:
    add     sp, #20
    pop     {r4, r5, r6, r7, pc}
/* ================================================================== */
/* ml3x_put: r0 = note. In range -> row, count++, Note On.
 * r4 = status, r5 = row, r6 = &count[], r7 = velocity. */
    .thumb_func
ml3x_put:
    cmp     r0, #0
    blt     ml3x_put_out
    cmp     r0, #127
    bhi     ml3x_put_out
    ldrb    r1, [r6]                /* notes in the row so far = this note's index */
        ldr     r2, =PACK
    ldrb    r2, [r2]                /* PACK */
    movs    r3, #INV_MASK
    ands    r3, r2                  /* the inversion (knob 3) */
    cmp     r1, r3
    bhs     1f
    adds    r0, #12                 /* the lowest n notes an octave up */
    cmp     r0, #127
    bhi     ml3x_put_out           /* ... unless that carries it past the top: then it is not played */
1:
    lsrs    r2, #2
    movs    r3, #INV_MASK           /* (r3 held the inversion; the mask again for the count) */
    ands    r2, r3
    adds    r2, #CNT_MIN            /* how many notes the chord may have (knob 4) */
    cmp     r1, r2
    bhs     ml3x_put_out           /* beyond: not played (its place in the row stays free: the next note takes it) */
        cmp     r1, #8
    bhs     ml3x_put_out
    strb    r0, [r5, r1]
    adds    r1, #1
    strb    r1, [r6]
    cmp     r1, #1
    beq     ml3x_put_tx             /* the first note (and every other: cs15's strum delay is gone, every note goes out at once) */
ml3x_put_tx:
    ldrb    r1, [r6]                /* the note just stored = row[count - 1] */
    subs    r1, #1
    ldrb    r1, [r5, r1]
    mov     r2, r7
    mov     r0, r4
    b       ml3x_tx
ml3x_put_out:
    bx      lr
/* ================================================================== */
/* cs14 helpers of the knobs (called from H1, sp 0 mod 8 there). */
/* ml3x_mode: refreshes the mode flag from the current program: ST4 := FON iff P[1] == PROG_DUAL (user program 1), else FOFF.
 * While the mode is on and the stock's pad mode S[0x29] is not 0 (chord / arpeggiator, switched on in another program
 * and shared by all of them) the stock's own FUN_08021288(mode object, 0) puts it back to 0 (cs15: the arpeggiator
 * must never run in the dual keyboard mode).
 * When the mode was just left every sounding chord note is switched off (the pad releases now belong to
 * the stock, which never saw those Note Ons); outside the mode the stock's pad mode S[0x29] is put back
 * to 0 (plain pads). -> Z = the dual keyboard mode is on. Clobbers r0-r3, keeps r4-r7. */
    .global ml3x_mode
    .thumb_func
ml3x_mode:
    ldr     r0, =ST4
    ldr     r1, [r0]                /* the mode flag as it was */
    ldr     r2, =PROG
    ldrh    r2, [r2]                /* the current program */
    cmp     r2, #PROG_DUAL           /* user program 1 only (stock S[1] = 2; user program 2 = PROG_DJ = 3 stays the stock's) */
    ldr     r3, =FON
    beq     1f
    ldr     r3, =FOFF             /* any other program: off */
1:
    str     r3, [r0]
    ldr     r2, =FON
    cmp     r3, r2
    beq     3f                      /* on: nothing else */
    cmp     r1, r2
    bne     2f                      /* was off, is off */
    push    {r1, r2, r3, lr}        /* 16 B (a bl follows: lr is ours to keep, sp stays 0 mod 8) */
    ldr     r0, =ST
    bl      ml3x_alloff             /* was on, is off */
    pop     {r1, r2, r3}
    pop     {r3}                    /* the caller's lr */
    mov     lr, r3
2:
    movs    r1, #0                  /* outside the mode: the plain pads */
    ldr     r2, =S29
    strh    r1, [r2]
3:
    ldr     r2, =FON
    cmp     r3, r2                  /* Z = the dual keyboard mode is on */
    bne     9f                      /* off: done */
    ldr     r2, =S29
    ldrh    r2, [r2]
    cmp     r2, #0
    beq     9f                      /* the stock's plain pads already: nothing to switch off */
    push    {r1, r2, r3, lr}        /* 16 B (a blx follows: lr is ours to keep, sp stays 0 mod 8) */
    ldr     r0, =MODEOBJ            /* the stock's mode object (the self of FUN_08024B20) */
    movs    r1, #0                  /* 0 = off: S[0x29] := 0 by FUN_08011780 and the arpeggiator stopped (the stock's own way out) */
    ldr     r3, =MODEOFF
    blx     r3
    pop     {r1, r2, r3}
    pop     {r3}                    /* the caller's lr */
    mov     lr, r3
    ldr     r2, =FON                /* r3 is the return address now: read the flag back */
    ldr     r3, =ST4
    ldr     r3, [r3]
    cmp     r3, r2                  /* Z = on, again */
9:
    bx      lr
/* ================================================================== */
/* ml3x_field: r0 = +-1, r1 = shift, r2 = limit, r3 = mask, r5 = ST. The field of PACK (bits `mask`,
 * sitting at `shift`) steps by r0 and wraps 0..limit-1; PACK is written back. -> r0 = the new value.
 * Clobbers r1-r3, keeps r4-r7. */
    .global ml3x_field
    .thumb_func
ml3x_field:
    push    {r0, r1, r2, r3}        /* 16 B: [0] step, [4] shift, [8] limit, [12] mask */
    ldrb    r3, [r5, #(PACK - ST)]
    mov     r2, r3
    lsrs    r2, r1                  /* shifted: the field's bits and every field above it */
    ldr     r0, [sp, #12]           /* the mask at its place in PACK */
    lsrs    r0, r1                  /* ... shifted along: the field's own bits (r1 = the shift is kept by lsrs) */
    ands    r2, r0                  /* the old value = the field's own bits only (without this every field above counted in: 0 -> 2) */
    ldr     r0, [sp]
    adds    r2, r2, r0
    cmp     r2, #0
    bge     1f
    ldr     r0, [sp, #8]
    adds    r2, r2, r0              /* below 0: from the top */
1:
    ldr     r0, [sp, #8]            /* the limit */
    cmp     r2, r0
    blo     2f
    subs    r2, r2, r0              /* at the limit: from 0 */
2:
    ldr     r0, [sp, #12]           /* the mask */
    mvns    r0, r0
    ands    r3, r0                  /* PACK without the field */
    ldr     r1, [sp, #4]            /* the shift */
    mov     r0, r2                  /* -> r0 = the new value, before r2 is shifted */
    lsls    r2, r1                 /* the new value at its place in PACK (r2 <<= the shift; `lsls r1, r2` would shift the shift itself) */
    orrs    r3, r2
    mov     r1, r3
    strb    r1, [r5, #(PACK - ST)]
    add     sp, #16
    bx      lr
/* ml3x_clamp: r0 = value, r1 = low, r2 = high -> r0 = the value held inside low..high. Clobbers the flags. */
    .global ml3x_clamp
    .thumb_func
ml3x_clamp:
    cmp     r0, r1
    bge     1f
    mov     r0, r1
1:
    cmp     r0, r2
    ble     2f
    mov     r0, r2
2:
    bx      lr
/* ml3x_num: r0 = signed value (-99..127) -> r0 = ST_BUF, holding its decimal text + NUL (a leading '-'
 * when negative; at most "-99" / "127": the 4 bytes of ST_BUF). Keeps r1-r3, r4-r7. */
    .global ml3x_num
    .thumb_func
ml3x_num:
    push    {r1, r2, r3, lr}        /* 16 B */
    ldr     r3, =ST_BUF
    movs    r1, #0
    str     r1, [r3]                /* four NULs */
    mov     r2, r3
    cmp     r0, #0
    bge     1f
    movs    r1, #0x2D               /* '-' */
    strb    r1, [r2]
    adds    r2, #1
    rsbs    r0, r0, #0
1:
    movs    r1, #0                  /* tens */
    movs    r3, #0                  /* hundreds */
2:
    cmp     r0, #10
    blo     3f
    subs    r0, #10
    adds    r1, #1
    cmp     r1, #10                 /* every ten tens: one hundred */
    blo     2b
    subs    r1, #10
    adds    r3, #1
    b       2b
3:
    cmp     r3, #0                  /* no hundreds: a tens digit only when it is not 0 */
    beq     5f
    adds    r3, #0x30
    strb    r3, [r2]
    adds    r2, #1
    b       6f                      /* hundreds written: the tens digit follows even when it is 0 (101) */
5:
    cmp     r1, #0
    beq     4f
6:
    adds    r1, #0x30
    strb    r1, [r2]
    adds    r2, #1
4:
    adds    r0, #0x30
    strb    r0, [r2]
    ldr     r0, =ST_BUF
    pop     {r1, r2, r3}
    pop     {r3}                    /* lr (v6-M: a pop without pc takes low registers only) */
    mov     lr, r3
    bx      lr
ml3x_p_chord:
    .ltorg              /* the pool of ml3x_chord / ml3x_put */
/* ================================================================== */
    .section .rodata.ml3x_dual, "a"
    .p2align 2
    .global ml3x_dual_rodata
ml3x_dual_rodata:
    .p2align 2
    .global ml3x_dual_tables
ml3x_dual_tables:
MINORTAB:                               /* [type - 3] 1 = minor scale: min, min7, min9, min11 */
    .byte 0,1,0,0,0,1,0,1,0,1
MAJROOT:                               /* major scale degrees 1..7, semitones */
    .byte 0,2,4,5,7,9,11
    .p2align 2
SCALES:                                /* 7 degrees + octave */
    .byte 0,2,4,5,7,9,11,12            /* major */
    .byte 0,2,3,5,7,8,10,12            /* minor */
        .p2align 2
    .global INV_NAMES                   /* one 4-byte entry per inversion (knob 3) */
INV_NAMES:
    .ascii  "Rt\0\0"
    .ascii  "1st\0"
    .ascii  "2nd\0"
    .p2align 1
    .global ml3x_mode_scales           /* (cs16) MODE_N scales of MODE_SCALE_W bytes: 7 degrees + the octave, all with the same tonic (tools/ml3x_layout.py: MODES) */
ml3x_mode_scales:
    .byte 0, 2, 4, 5, 7, 9, 11, 12   /* 0  (never read: mode 0 keeps the chord type's own scale) */
    .byte 0, 2, 4, 5, 7, 9, 11, 12   /* 1  Ionian     = the major scale */
    .byte 0, 2, 3, 5, 7, 9, 10, 12   /* 2  Dorian */
    .byte 0, 1, 3, 5, 7, 8, 10, 12   /* 3  Phrygian */
    .byte 0, 2, 4, 6, 7, 9, 11, 12   /* 4  Lydian */
    .byte 0, 2, 4, 5, 7, 9, 10, 12   /* 5  Mixolydian */
    .byte 0, 2, 3, 5, 7, 8, 10, 12   /* 6  Aeolian    = the natural minor scale */
    .byte 0, 1, 3, 5, 6, 8, 10, 12   /* 7  Locrian */
    .p2align 2
    .global ml3x_dual_strings          /* the popup lines (tools/ml3x_layout.py: POPUP_STRINGS, in this order) */
ml3x_dual_strings:
    .global str_ctype                /* read from cs1 (ml3x_chordsel.S) too */
str_ctype:
    .asciz "Chord Type"
str_poct:
    .asciz "Pad Octave"
str_inv:
    .asciz "Inversion"
str_cnt:
    .asciz "Chord Notes"
str_koct:
    .asciz "Key Octave"
str_tr:
    .asciz "Transpose"
str_vel:
    .asciz "Pad Vel"
str_mode:
    .asciz "Scale Mode"
    .include "ml3x_names.inc"          /* the chord type names, then the scale mode names, after the strings (generated from ml3x_layout.py: CHORD_NAMES / MODE_NAMES) */
    .balign 4, 0xFF                    /* the image ends on a word: ml3x_echo_calc sums whole words up to the image end */
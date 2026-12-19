/* MiniLab 3 fw1 (build 1466) — on-device chord type selection ("自动和弦选择").
 *
 * Loaded at 0x0803717C (tail of flash page 110, verified writable with ext1). The module
 * keeps sp 8-aligned across its stock calls and every entry first calls ml3x_probe (black box,
 * ml3x_diag.S in page 111: hook counter / tag; keeps r0-r3 and ip). The new type is announced
 * as MIDI marker 'C' and shown as the stock popup "Chord Type" / <name> (ml3x_popup in
 * ml3x_dual.S).
 * Two steps are done here:
 *
 *   1. ml3x_step(step = +-1): the one step both ways below share -- guard (no step while a
 *      keyboard note still sounds), type wrap 1..13, apply, marker 'C', popup.
 *   2. ml3x_apply type -> B[0x22] + B[0], B[1+i]
 *
 * Reached through 3 patches in the official image:
 *
 *   1. word @0x08034430 := ml3x_enc12|1
 *      FUN_08023F80's control jump table, entry 12 = main encoder rotation in a Shift combo
 *      (Shift held). We arrive via `mov pc,r3` with FUN_08023F80's frame live:
 *      r4 = self, r0 = self, r1 = id(12). Chord mode off -> run the stock
 *      handler 0x08024054 exactly as before.
 *   2. H1 (ml3x_enc in ml3x_dual.S, hook 0x080132F0): the main encoder without Shift while
 *      the stock's chord mode is on or dual keyboard is on -> ml3x_step with the sign of the
 *      event value, the event swallowed there.
 *   3. bl @0x08021A88 (FUN_080219F8: Hold off->on) FUN_080218B8 -> ml3x_load
 *      chord type 1..12: generate the live chord from the type table;
 *      0/13 (Off/User): stock load from the recorded copy.
 *
 * State object 0x20000EB8:
 *   S[i]  = *(s16*)(obj + 2*i + 0x3D6)   S[0] = chord mode on
 *   B[i]  = *(s16*)(obj + 2*(i+0x10) + 0x362)
 *           B[0] = live chord note count, B[1+i] = live offsets (semitones above root)
 *           B[0x22] = chord type slot (MCC "Chord type", P42 c=3 r=0x35)
 *   param[i] = *(s16*)(obj + 2*(i+0x28) + 0x92)   param[0x1B] = main encoder delta
 * mgr = *(0x08036770); [mgr+0x1C] = keyboard object, its note queue at +0x72.
 */
    .syntax unified
    .cpu cortex-m0plus
    .thumb
    .section .text.ml3x, "ax"

    .equ OBJ,        0x20000EB8
    .equ MGRLIT,     0x08036770
    .equ GETS,       0x0800CCE1     /* FUN_0800CCE0(obj, id)      -> S[id]      */
    .equ GETB,       0x0800DD1D     /* FUN_0800DD1C(obj, idx)     -> B[idx]     */
    .equ SETB,       0x0802181D     /* FUN_0802181C(obj, idx, val) B = val + notify */
    .equ GETP,       0x0800CE25     /* FUN_0800CE24(obj, id)      -> param[id]  */
    .equ QEMPTY,     0x0800DF9F     /* FUN_0800DF9E(queue)        -> nonzero = empty */
    .equ ORIG_LOAD,  0x080218B9     /* FUN_080218B8 stock chord load */
    .equ ORIG_ENC,   0x08024055     /* stock main-encoder CC handler */
    .equ RET1,       0x08023FEB     /* `movs r0,#1` then FUN_08023F80 epilogue */
    .include "ml3x_defs.inc"              /* the probe tags / markers: from tools/ml3x_layout.py (generated) */

/* ------------------------------------------------------------------ */
    .global ml3x_enc12
    .thumb_func
ml3x_enc12:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4                  /* 24 B: stock functions are called with sp 8-aligned */
    movs    r0, #TAG_ENC12
    bl      ml3x_probe              /* black box: keeps r0-r3 and ip */
    ldr     r0, =OBJ
    movs    r1, #0
    ldr     r3, =GETS
    blx     r3                      /* S[0] */
    cmp     r0, #0
    beq     .Lorig                  /* chord mode off: stock behaviour */

    /* delta byte: sign rule covers 2's complement, binary offset (0x40) and
     * sign/magnitude single steps: 0x3F / 0x7F / negative = left, else right */
    ldr     r0, =OBJ
    movs    r1, #0x1B
    ldr     r3, =GETP
    blx     r3
    sxtb    r6, r0
    cmp     r6, #0
    beq     .Ldone
    cmp     r6, #0x40
    beq     .Ldone
    movs    r5, #1
    cmp     r6, #0
    blt     .Lneg
    cmp     r6, #0x7F
    beq     .Lneg
    cmp     r6, #0x3F
    beq     .Lneg
    b       .Lhave
.Lneg:
    rsbs    r5, r5, #0
.Lhave:
    mov     r0, r5
    bl      ml3x_step               /* type +-1, marker 'C', popup; its guard: a sounding keyboard note -> nothing done */
.Ldone:
    ldr     r3, =RET1               /* swallowed either way (handled = 1) */
    add     sp, #4
    pop     {r4, r5, r6, r7}
    add     sp, #4                  /* drop saved lr; sp = FUN_08023F80 frame again */
    bx      r3
.Lorig:
    ldr     r3, =ORIG_ENC
    add     sp, #4
    pop     {r4, r5, r6, r7}
    add     sp, #4
    bx      r3

/* ------------------------------------------------------------------ */
/* ml3x_step(r0 = +-1): chord type one step, -> r0 = 1 done / 0 nothing done.
 * Nothing is done while a keyboard note is still sounding (the stock's note queue of the
 * keyboard object non-empty), so a chord never changes under a held note.
 * type = min(B[0x22], 13) + step, wrapping 1..13 (0 Off + right -> 1 Octave, 13 + right -> 1).
 * Callers: ml3x_enc12 (FUN_08023F80 frame, sp 8-aligned) and H1 (ml3x_dual.S, our frame,
 * sp 8-aligned). Keeps r4-r7 of its caller. */
    .global ml3x_step
    .thumb_func
ml3x_step:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4                  /* 24 B: stock functions are called with sp 8-aligned */
    mov     r5, r0                  /* step */
    ldr     r3, =MGRLIT
    ldr     r3, [r3]
    ldr     r3, [r3, #0x1C]
    mov     r0, r3
    adds    r0, #0x72               /* keyboard note queue (object + 0x72) */
    ldr     r3, =QEMPTY
    blx     r3
    cmp     r0, #0
    beq     .Lquiet                 /* returns 0 when non-empty -> nothing done */

    ldr     r0, =OBJ
    movs    r1, #0x22
    ldr     r3, =GETB
    blx     r3
    cmp     r0, #13
    ble     .Lst2
    movs    r0, #13
.Lst2:
    adds    r0, r0, r5
    cmp     r0, #1
    bge     .Lsw1
    movs    r0, #13
.Lsw1:
    cmp     r0, #13
    ble     .Lsw2
    movs    r0, #1
.Lsw2:
    mov     r6, r0                  /* r6 = new type */
    ldr     r3, =ml3x_apply
    blx     r3

    /* marker 'C' = the new chord type (keeps r4-r7, so r6 = type survives) */
    movs    r0, #MARK_C
    mov     r1, r6
    bl      ml3x_mark

    /* popup "Chord Type" / the name of the new type: one fixed-width entry per type slot (r6 = type) */
    ldr     r0, =ml3x_chord_names
    movs    r1, #CHORD_NAME_LEN
    muls    r1, r6
    adds    r2, r0, r1
    ldr     r1, =str_ctype
    bl      ml3x_popup
    movs    r0, #1
    b       .Lsout
.Lquiet:
    movs    r0, #0
.Lsout:
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}

/* ------------------------------------------------------------------ */
/* ml3x_apply(type in r0): store B[0x22]; for 1..12 write B[0]=n, B[1+i]=off[i].
 * The recorded copy (B[0x11], B[0x12+i]) is never touched, so "User" survives. */
    .global ml3x_apply
    .thumb_func
ml3x_apply:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4                  /* 24 B: stock functions are called with sp 8-aligned */
    mov     r4, r0
    ldr     r0, =OBJ
    movs    r1, #0x22
    mov     r2, r4
    ldr     r3, =SETB
    blx     r3
    subs    r0, r4, #1
    cmp     r0, #11
    bhi     .Lleave                  /* 0 Off / 13 User: nothing to generate */
    lsls    r1, r0, #3               /* entry = table + 7*(type-1) */
    subs    r1, r1, r0
    ldr     r5, =chord_tab
    adds    r5, r1
    ldrb    r6, [r5]                 /* n */
    ldr     r0, =OBJ
    movs    r1, #0
    mov     r2, r6
    ldr     r3, =SETB
    blx     r3
    movs    r7, #1
.Lloop:
    cmp     r7, r6
    bhi     .Lleave
    ldrb    r2, [r5, r7]
    ldr     r0, =OBJ
    mov     r1, r7
    ldr     r3, =SETB
    blx     r3
    adds    r7, #1
    b       .Lloop
.Lleave:
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}

/* ------------------------------------------------------------------ */
/* Replaces `bl FUN_080218B8` at 0x08021A88. r0 on entry is irrelevant to
 * the stock loader but is preserved anyway. */
    .global ml3x_load
    .thumb_func
ml3x_load:
    push    {r4, r5, r6, lr}
    mov     r4, r0
    movs    r0, #TAG_LOAD
    bl      ml3x_probe              /* black box: keeps r0-r3 and ip */
    ldr     r0, =OBJ
    movs    r1, #0x22
    ldr     r3, =GETB
    blx     r3
    subs    r0, #1
    cmp     r0, #11
    bhi     .Lstock
    adds    r0, #1
    ldr     r3, =ml3x_apply
    blx     r3
    pop     {r4, r5, r6, pc}
.Lstock:
    ldr     r3, =ORIG_LOAD
    mov     r0, r4
    blx     r3                      /* stock loader returns here */
    pop     {r4, r5, r6, pc}

/* ------------------------------------------------------------------ */
    .section .rodata.ml3x, "a"
    .p2align 2
    .global chord_tab
chord_tab:                               /* n, off1..off6 (semitones above root) */
    .byte 2, 0,12, 0, 0, 0, 0            /* 1  Octave */
    .byte 2, 0, 7, 0, 0, 0, 0            /* 2  Fifth  */
    .byte 3, 0, 4, 7, 0, 0, 0            /* 3  Maj    */
    .byte 3, 0, 3, 7, 0, 0, 0            /* 4  min    */
    .byte 3, 0, 2, 7, 0, 0, 0            /* 5  sus2   */
    .byte 3, 0, 5, 7, 0, 0, 0            /* 6  sus4   */
    .byte 4, 0, 4, 7,11, 0, 0            /* 7  Maj7   */
    .byte 4, 0, 3, 7,10, 0, 0            /* 8  min7   */
    .byte 5, 0, 4, 7,11,14, 0            /* 9  Maj9   */
    .byte 5, 0, 3, 7,10,14, 0            /* 10 min9   */
    .byte 6, 0, 4, 7,11,14,17            /* 11 Maj11  */
    .byte 6, 0, 3, 7,10,14,17            /* 12 min11  */

/* MiniLab 3 fw1 (build 1466) — extension "black box", cs6: the record leaves the device by
 * itself as USB MIDI (cs3 could only show it in a popup; those popups are gone). cs6 replaces
 * the two fields that are always 0 on a Cortex-M0+ (CFSR / BFAR: it has neither) by what tells
 * a fault apart: DFSR, the pending exception, whether debug is enabled, and the word the device
 * really has at the stacked PC.
 *
 * Lives in flash page 111 (0x08037800..). Six parts:
 *
 *   ml3x_probe(tag in r0)   called first thing in the dual keyboard paths of the button / pad /
 *       key hooks, in the knob hook and by cs1 (the pass paths do not call it: with dual
 *       keyboard off they leave what v18 leaves in the registers, on the stack and in RAM --
 *       except the tag byte DIAG+8, which every one of those hook bodies writes first (its
 *       "touch"), so a record shows whether the body was reached at all: 0x20 / 0x30 / 0x40 =
 *       button / pad / key hook reached, stock path; 0x21 / 0x31 / 0x41 = reached, dual
 *       keyboard path). Keeps r0-r3, r4-r7 and ip; clobbers only lr (every caller saves lr
 *       first).
 *       tag -> DIAG+8, hook counter DIAG+4++, sp at the hook entry -> DIAG+48 and the lowest
 *       ever -> DIAG+12, the dual keyboard flags word -> DIAG+56 (so a fault record shows
 *       whether dual keyboard was on).
 *       Tags: 0x10 knob hook; 0x20 / 0x30 / 0x40 button / pad / key hook reached;
 *       0x21 / 0x31 / 0x41 = button / pad / key hook, dual keyboard path; 0x50 / 0x60 = cs1
 *       main encoder / chord load.
 *       Then calls ml3x_report for the tags 0x10, 0x31, 0x41 and 0x50 (the stock sends MIDI
 *       in those contexts too; from the raw button layer and the Hold handler it does not).
 *   ml3x_report()           sends the next 12 symbols of the record as CC messages on MIDI
 *       channel 16 (tools/mididump.py listens): status 0xBF, CC number = 0x40 + symbol
 *       index, value = symbol (7 bits). The record is 51 symbols, sent round and round from a
 *       cursor that persists, 12 per call: 5 events carry one complete copy whatever the cursor
 *       was. Which record a copy carries is decided when the copy starts (cursor 0): pending
 *       fault copies first (FAULTP), then pending echo copies (ECHOP), otherwise the alive /
 *       last fault record (PROD = RECS + 2 after a reset or a new record, so it goes out twice,
 *       and once more every 256 hook events, so a listener that is started later only has to
 *       wait). Nothing is sent during the first 3 s after a reset (the stock's MIDI output is
 *       not up). A tick lower than the one seen before means the device was reset by something
 *       else than ml3x_fault: that is reported too (the current record, again).
 *       Keeps r1-r7, ip; clobbers r0 (the probe saves it).
 *   ml3x_echo_calc()        fills the echo record: reads the 4 bytes at the six hook sites of
 *       the running image back from flash and sums the words of five flash ranges, so the
 *       listener can compare what the device really executes with the image that was flashed
 *       (cs4 faulted at a hook whose bytes the DFU transfer had delivered, as far as the PC
 *       could tell). Called at the start of every echo copy. Keeps r4-r7 and ip.
 *   ml3x_nmi     target of the NMI vector (0x08008808). An NMI with SYSCFG_CFGR2.SRAM_PEF set
 *       is an SRAM parity error, which is what reading SRAM that was never written since
 *       power-on gives when the RAM_PARITY_CHECK option bit is 0 (the factory state is
 *       programmed by ST; unknown on this device): our two RAM blocks are exactly such SRAM.
 *       The handler clears the flag, writes both blocks from scratch (dual keyboard off, no
 *       fault, record type 'r') and returns: the interrupted load is re-executed and now reads
 *       a written word. Any other NMI falls into ml3x_fault.
 *   ml3x_fault   target of the HardFault vector (0x0800880C) (stock: `b .`, a permanent
 *       freeze). Stores the exception frame, EXC_RETURN, ICSR, the pending exception | debug
 *       enabled, DFSR, the flash word at the stacked PC and the last tag,
 *       sets two pending copies of the fault record, counts faults, switches dual keyboard
 *       off, then requests a system reset. RAM keeps everything across the reset, power-off
 *       clears it.
 *   ml3x_mark    two CC messages for the dual keyboard / cs1 markers.
 *
 * Every symbol is 7 bits (a CC value is 0..127): symbol k of a word = bits 7k..7k+6.
 * Alive / fault record:
 *   0        'F' (0x46) = fault record  /  'A' (0x41) = alive (no fault since power-on)  /
 *            'r' (0x72) = alive, after an SRAM parity recovery
 *   1-4      stacked PC, bits 0..27
 *   5        stacked xPSR: bits 0..5 exception number (0 = thread mode), bit 6 = T bit
 *   6-10     stacked LR, bits 0..34 (0xFFFFFFF9 etc. = the fault happened inside a handler)
 *   11       tag of the last hook entered (bits 0, 4..6; the tags never use bits 1-3; in a fault
 *            record: the tag at the fault) | SYSCFG_CFGR2.SRAM_PEF << 1
 *            | FLASH_OPTR.RAM_PARITY_CHECK (1 = parity check disabled) << 2
 *   12       fault count bits 0..4 in bits 1..5, bit 6 = dual keyboard was on (fault record: at the
 *            fault; alive record: at the last hook entry)
 *   13-15    sp at the fault, bits 0..20
 *   16-18    sp at the last hook entry (hook stack not yet used), bits 0..20
 *   19-21    lowest sp ever seen at a hook entry, bits 0..20
 *   22       ICSR: bits 0..5 VECTACTIVE (2 = NMI, 3 = HardFault), bit 6 ISRPENDING
 *   23       stacked xPSR bits 28..31: N Z C V
 *   24       at the fault: ICSR bits 12..17 VECTPENDING (the lowest pending exception) | DHCSR.C_DEBUGEN << 6
 *   25       DFSR (0xE000ED30), bits 0..4 HALTED / BKPT / DWTTRAP / VCATCH / EXTERNAL: a debug event was
 *            latched. The Cortex-M0+ has no CFSR / HFSR / BFAR (they read as 0), so this is all a
 *            fault record can say about the cause.
 *   26-30    the 32-bit flash word the stacked PC is in (PC rounded down to a word: a 32-bit instruction
 *            at +2 mod 4 starts there), as the device reads it right in the handler; 0xFFFFFFFF = the PC
 *            is outside the flash (not read; erased flash reads the same)
 *   31-34    stacked r0, bits 0..27      35-38 r1      39-42 r2      43-46 r3
 *   47-50    hook counter, bits 0..27
 * In the alive record every field but 11-21 and 47-50 is 0.
 * Echo record (read back from flash by ml3x_echo_calc):
 *   0        'E' (0x45)
 *   1-30     the words at the six hook sites, 5 symbols (35 bits) each: H5 0x0800E288,
 *            H2 0x0801D8F0, H3 0x080130D8, H1 0x080132F0, cs1 0x08021A88, cs1 0x08034430
 *   31-50    the sum of the words in five flash ranges, 4 symbols (28 bits) each:
 *            0x0800E000..0x0800E800, 0x08013000..0x08013800, 0x0801D800..0x0801E000,
 *            0x08037000..0x08037800, 0x08037800..end of the image
 * Markers (ml3x_mark): CC 0x40 = 0x44 'D' + CC 0x41 = dual keyboard 1 on / 0 off;
 * CC 0x40 = 0x50 'P' + CC 0x41 = pad octave + 4; CC 0x40 = 0x43 'C' + CC 0x41 = chord type.
 *
 * DIAG block 0x20020060 (152 B), right after the 88 B state block at 0x20020000:
 *   +0 magic, +4 hook counter, +8 tag, +9 pending exception | debug enabled (fault), +10 record cursor (u16),
 *   +12 lowest sp,
 *   +16 fault record: +16 magic, +20 PC, +24 LR, +28 xPSR, +32 tag | dual keyboard on at the fault << 8,
 *   +36 sp, +40 ICSR, +44 fault count, +48 hook entry sp, +52 EXC_RETURN, +56 dual flags word at the
 *   last hook entry (the probe), +60..+72 r0-r3,
 *   +76 r12, +80 DFSR, +84 the flash word at the stacked PC; +88 records sent (u16), +90 records produced (u16),
 *   +92 parity recovery happened, +96 tick at the last report;
 *   +100 echo copies still to send (u16), +102 fault copies still to send (u16),
 *   +104 record kind of the copy in progress ('F' / 'E' / 'A'), +108..+151 the echo words (11).
 * The system tick is the stock getter through *(0x200006D8) (ms), called the way the stock
 * does it (42 places, e.g. 0x0800DC7E). RAM keeps its content across a system reset on this
 * device: the stock does the same (app writes 0xDEADBEEF to 0x20000000 then resets, bootloader
 * 0x0800110C reads it).
 * Every constant below (block layout, record symbols, tags, frames) is a name defined once in
 * tools/ml3x_layout.py and generated into ml3x_defs.inc / ml3x_echo.inc (a guard per constant:
 * the assembler stops when anything disagrees). Plain numbers stay only where they are that --
 * small loop steps, register offsets of 4, shifts of one.
 */
    .syntax unified
    .cpu cortex-m0plus
    .thumb
    .section .text.ml3x_diag, "ax"

    .include "ml3x_defs.inc"              /* tools/ml3x_layout.py generates it: every constant + a guard per constant */

/* ================================================================== */
    .global ml3x_probe
    .thumb_func
ml3x_probe:
    push    {r0, r1, r2, r3, lr}
    sub     sp, #(PROBE_FRAME - 20) /* 24 B frame, sp 8-aligned for ml3x_report */
    ldr     r1, =DIAG
    ldr     r2, [r1]
    ldr     r3, =DIAGM
    cmp     r2, r3
    beq     1f                      /* already initialised */
    str     r3, [r1]
    movs    r2, #0
    str     r2, [r1, #4]
    strh    r2, [r1, #CURSOR - DIAG]
    str     r2, [r1, #MINSP - DIAG]
    strb    r2, [r1, #TAG - DIAG]       /* a byte store (as in ml3x_fault): DIAG+9 is the fault handler's pending exception | debug enable */
    strb    r2, [r1, #FPEND - DIAG]     /* the block is being created here, so no fault was ever recorded */
    str     r2, [r1, #RECS - DIAG]      /* RECS = PROD = 0 */
    str     r2, [r1, #PFLAG - DIAG]     /* no parity recovery */
    str     r2, [r1, #LASTTICK - DIAG]
    str     r2, [r1, #ECHOP - DIAG]     /* no echo / fault copy pending (ECHOP and FAULTP are one word), no copy in progress */
    str     r2, [r1, #CUR - DIAG]
    adds    r1, #(FPC - DIAG)
    ldr     r3, [r1]
    ldr     r2, =FAULM
    cmp     r3, r2
    beq     1f                      /* a fault before the first hook: the fault handler initialised the block, its record stays */
    movs    r2, #0
    movs    r3, #FWORDS
0:  str     r2, [r1]                /* DIAG+16 .. DIAG+84: the 18 words of the fault record */
    adds    r1, #4
    subs    r3, #1
    bne     0b                      /* r1 = DIAG + 88 = RECS now */
    movs    r3, #ECHO_COPIES
    strh    r3, [r1, #ECHOP - RECS] /* ECHOP: two copies of the echo record first */
    adds    r3, #1
    strh    r3, [r1, #PROD - RECS]  /* PROD: ... then one copy of the alive record */
1:  ldr     r1, =DIAG
    strb    r0, [r1, #TAG - DIAG]
    ldr     r2, [r1, #HOOKS - DIAG]
    adds    r2, #1
    str     r2, [r1, #HOOKS - DIAG]
    mov     r2, sp
    adds    r2, #PROBE_FRAME       /* the hook entry sp = below our frame */
    str     r2, [r1, #ESP - DIAG]
    ldr     r3, [r1, #MINSP - DIAG]
    cmp     r3, #0
    beq     2f                      /* not measured yet */
    cmp     r2, r3
    bhs     3f                      /* higher than the lowest so far */
2:  str     r2, [r1, #MINSP - DIAG]
3:  ldr     r2, =ST4
    ldr     r2, [r2]
    str     r2, [r1, #FDUAL - DIAG]
    cmp     r0, #TAG_LOAD
    beq     5f                      /* chord load (Hold button) and the raw button layer: */
    cmp     r0, #TAG_BTN_DUAL      /* the stock sends no MIDI there */
    beq     5f
4:  bl      ml3x_report             /* keeps r1-r7, ip; r0 is on our stack */
5:  add     sp, #4
    pop     {r0, r1, r2, r3, pc}
ml3x_p_probe:
    .ltorg

/* ================================================================== */
    .global ml3x_report
    .thumb_func
ml3x_report:
    push    {r1, r2, r3, r4, r5, r6, r7, lr}
    sub     sp, #8
    mov     r1, ip                  /* r12 cannot be stored directly on v6-M */
    str     r1, [sp]
    ldr     r1, =TICKP              /* nothing before the stock is up and running */
    ldr     r3, [r1]
    cmp     r3, #0
    beq     ml3x_report_out         /* tick not installed yet */
    blx     r3                      /* -> tick (ms) */
    lsrs    r1, r0, #TICK_SHIFT
    cmp     r1, #TICK_MIN_TOP
    blo     ml3x_report_out         /* never during the first 3 s after a reset */
    ldr     r4, =DIAG
    ldr     r1, [r4, #LASTTICK - DIAG]
    str     r0, [r4, #LASTTICK - DIAG]   /* the tick at this report */
    mov     r7, r4
    adds    r7, #(RECS - DIAG)      /* r7 = RECS, r7+2 = PROD */
    cmp     r0, r1
    bhs     1f
    ldrh    r3, [r7]
    adds    r3, #RESET_COPIES
    strh    r3, [r7, #PROD - RECS]  /* the tick went backwards: reset by something else -> two copies */
1:  ldr     r2, =ECHOP              /* byte / halfword offsets stop at 31 / 62: through a pointer */
    ldrh    r3, [r2]
    cmp     r3, #0
    bne     2f                      /* echo copies pending */
    ldrh    r3, [r2, #2]
    cmp     r3, #0
    bne     2f                      /* fault copies pending */
    ldrh    r3, [r7]                /* records sent */
    ldrh    r1, [r7, #2]            /* records produced */
    cmp     r3, r1
    blo     2f                      /* a record is waiting */
    ldr     r1, [r4, #HOOKS - DIAG]
    lsls    r1, r1, #HOOK_PERIOD_SHIFT   /* nothing new: one more copy when the low byte of the hook counter is 0
                                     * (every 256 hook events); Z is set only then */
    bne     ml3x_report_out
    adds    r1, r3, #1
    strh    r1, [r7, #2]
2:  ldrh    r5, [r4, #CURSOR - DIAG]    /* cursor = symbol index */
    ldr     r6, =NREP
ml3x_report_loop:
    cmp     r5, #0
    bne     5f                      /* not the start of a copy: CUR stays */
    ldr     r2, =ECHOP              /* a copy starts: fault record first, then the echo, else alive */
    ldrh    r3, [r2, #2]
    cmp     r3, #0
    beq     3f
    movs    r3, #TYPE_F
    strb    r3, [r2, #CUR - ECHOP]
    b       5f
3:  ldrh    r3, [r2]
    cmp     r3, #0
    beq     4f
    movs    r3, #TYPE_E
    strb    r3, [r2, #CUR - ECHOP]
    bl      ml3x_echo_calc          /* this copy's words are read back from flash right now; keeps r4-r7, ip */
    b       5f
4:  movs    r3, #TYPE_A
    strb    r3, [r2, #CUR - ECHOP]
5:  mov     r0, r5
    bl      ml3x_sym                /* -> r0 = symbol (clobbers r1-r3) */
    mov     r2, r0
    mov     r1, r5
    adds    r1, #CC0                /* CC number */
    movs    r0, #CCSTAT             /* CC, channel 16 */
    bl      ml3x_tx                 /* keeps r4-r7 */
    adds    r5, #1
    cmp     r5, #NSYM
    blo     6f
    movs    r5, #0
    ldrh    r0, [r7]
    adds    r0, #1
    strh    r0, [r7]                /* one more complete record */
    ldr     r2, =ECHOP              /* the finished copy counts down: FAULTP for 'F', ECHOP for 'E' */
    ldrb    r3, [r2, #CUR - ECHOP]
    cmp     r3, #TYPE_F
    bne     7f
    ldrh    r3, [r2, #FAULTP - ECHOP]
    subs    r3, #1
    strh    r3, [r2, #FAULTP - ECHOP]
    b       8f
7:  cmp     r3, #TYPE_E
    bne     8f
    ldrh    r3, [r2]
    subs    r3, #1
    strh    r3, [r2]
8:  ldrh    r3, [r2, #FAULTP - ECHOP]   /* nothing pending any more: stop right here (cursor 0, no half-started copy) */
    cmp     r3, #0
    bne     6f
    ldrh    r3, [r2]
    cmp     r3, #0
    bne     6f
    ldrh    r3, [r7]
    ldrh    r0, [r7, #2]
    cmp     r3, r0
    blo     6f
    strh    r5, [r4, #CURSOR - DIAG]
    b       ml3x_report_out
6:  subs    r6, #1
    bne     ml3x_report_loop
    strh    r5, [r4, #CURSOR - DIAG]
ml3x_report_out:
    ldr     r1, [sp]
    mov     ip, r1
    add     sp, #8
    pop     {r1, r2, r3, r4, r5, r6, r7, pc}
ml3x_p_report:
    .ltorg

/* ================================================================== */
/* ml3x_echo_calc: ECHO[0..5] = the 4 bytes at the six hook sites (read back from flash),
 * ECHO[6..10] = the sum of the words in the five ranges of ml3x_echo_tab. No calls.
 * Keeps r0-r7 and ip. */
    .global ml3x_echo_calc
    .thumb_func
ml3x_echo_calc:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4
    ldr     r4, =ECHO
    ldr     r0, =ml3x_echo_tab
    movs    r1, #NSITE
1:  ldr     r2, [r0]                /* the hook site */
    ldr     r2, [r2]                /* what is there now */
    str     r2, [r4]
    adds    r0, #4
    adds    r4, #4
    subs    r1, #1
    bne     1b
    movs    r1, #NRANGE
2:  ldr     r2, [r0]                /* range start */
    ldr     r3, [r0, #4]            /* range end */
    movs    r5, #0
3:  ldr     r6, [r2]
    adds    r5, r6
    adds    r2, #4
    cmp     r2, r3
    blo     3b
    str     r5, [r4]
    adds    r0, #8
    adds    r4, #4
    subs    r1, #1
    bne     2b
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}
ml3x_p_echo:
    .ltorg

/* ================================================================== */
/* ml3x_sym_echo: entered from ml3x_sym after its `push {lr}`; r0 = 1..50. Ends in
 * ml3x_sym_shift / ml3x_sym_out (the pop is there). */
ml3x_sym_echo:
    cmp     r0, #0
    bne     9f                      /* 0: the type letter itself */
    movs    r0, #TYPE_E
    b       ml3x_sym_out
9:  subs    r0, #S_EHOOK            /* 0..49 */
    cmp     r0, #(S_ESUM - 1)
    bhs     3f                      /* 31-50: the range sums, 4 symbols each */
    movs    r1, #0                  /* 1-30: the hook words, 5 symbols each */
1:  cmp     r0, #HOOK_SYMS
    blo     2f
    subs    r0, #HOOK_SYMS
    adds    r1, #1                  /* r1 = word index */
    b       1b
2:  lsls    r3, r1, #2
    ldr     r2, =ECHO
    adds    r2, r2, r3
    ldr     r2, [r2]
    mov     r1, r0                  /* k */
    b       ml3x_sym_shift
3:  subs    r0, #(S_ESUM - 1)       /* 0..19 */
    movs    r1, #NSITE              /* words 6..10 */
4:  cmp     r0, #SUM_SYMS
    blo     5f
    subs    r0, #SUM_SYMS
    adds    r1, #1
    b       4b
5:  lsls    r3, r1, #2
    ldr     r2, =ECHO
    adds    r2, r2, r3
    ldr     r2, [r2]
    mov     r1, r0
    b       ml3x_sym_shift
ml3x_p_sym_echo:
    .ltorg

/* ================================================================== */
/* ml3x_sym: r0 = symbol index 0..NSYM-1 -> r0 = 7-bit symbol. No calls. Clobbers r1-r3.
 * Field words are shifted right 7 bits per symbol by a loop (v6-M has no variable shift). */
    .thumb_func
ml3x_sym:
    push    {lr}
    ldr     r1, =CUR
    ldrb    r1, [r1]
    cmp     r1, #TYPE_E              /* 'E': the echo record */
    beq     ml3x_sym_echo
    cmp     r0, #0
    bne     1f                      /* 0: record type */
    ldr     r1, =FPC
    ldr     r2, [r1]
    ldr     r3, =FAULM
    movs    r0, #TYPE_A
    cmp     r2, r3
    bne     11f
    movs    r0, #TYPE_F
    b       ml3x_sym_out
11: ldr     r1, =PFLAG
    ldr     r2, [r1]
    cmp     r2, #0
    bne     12f                     /* nonzero -> 'r' (a conditional branch only reaches +-256 B) */
    b       ml3x_sym_out            /* 'A' */
12: movs    r0, #TYPE_R
    b       ml3x_sym_out
1:  cmp     r0, #S_XPSR
    bhs     2f                      /* 1-4: PC */
    ldr     r2, =F_PC
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_PC
    b       ml3x_sym_shift
2:  cmp     r0, #S_XPSR
    bne     3f                      /* 5: xPSR -> exception number | T bit << 6 */
    ldr     r1, =FXPSR
    ldr     r2, [r1]
    lsrs    r3, r2, #XPSR_T_BIT     /* bit 24 (T) -> bit 0 */
    lsls    r3, r3, #SYM_T_BIT
    movs    r1, #(1 << SYM_T_BIT)
    ands    r3, r1
    movs    r1, #EXC_MASK
    ands    r2, r1
    orrs    r2, r3
    mov     r0, r2
    b       ml3x_sym_out
3:  cmp     r0, #S_TAG
    bhs     4f                      /* 6-10: LR */
    ldr     r2, =FLR
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_LR
    b       ml3x_sym_shift
4:  cmp     r0, #S_TAG
    bne     5f                      /* 11: tag | SRAM_PEF << 1 | RAM_PARITY_CHECK << 2 (a CC value is 7 bits; the tags only
                                     * use bits 0 and 4..6, so bits 1 and 2 are free for these two facts) */
    ldr     r1, =DIAG
    adds    r1, #(TAG - DIAG)       /* the tag of the last hook entered (a fault record: the one at the fault) */
    ldr     r2, =FPC
    ldr     r2, [r2]
    ldr     r3, =FAULM
    cmp     r2, r3
    bne     43f
    adds    r1, #(FTAG - TAG)
43: ldrb    r2, [r1]
    movs    r3, #TAGMASK            /* bits 0 and 4..6 only: a CC value is 7 bits */
    ands    r2, r3
    ldr     r1, =SYSCFG_CFGR2
    ldr     r1, [r1]
    lsls    r1, r1, #(31 - PEF_BIT) /* bit 8 SRAM_PEF -> N */
    bpl     41f
    movs    r1, #(1 << TAG_PEF_BIT)
    orrs    r2, r1
41: ldr     r1, =FLASH_OPTR
    ldr     r1, [r1]
    lsls    r1, r1, #(31 - PAR_BIT) /* bit 22 RAM_PARITY_CHECK -> N */
    bpl     42f
    movs    r1, #(1 << TAG_PAR_BIT)
    orrs    r2, r1
42: mov     r0, r2
    b       ml3x_sym_out
5:  cmp     r0, #S_CNT
    bne     6f                      /* 12: fault count bits 0..4 << 1 | dual keyboard was on << 6 */
    ldr     r1, =FCNT
    ldr     r2, [r1]
    movs    r3, #CNT_MASK
    ands    r2, r3
    lsls    r2, r2, #CNT_SHIFT
    ldr     r1, =FPC
    ldr     r3, [r1]
    ldr     r1, =FAULM
    cmp     r3, r1
    beq     53f                     /* fault record: FTAG bit 8 = on at the fault (never written otherwise) */
    ldr     r1, =FDUAL              /* alive record: the flags word at the last hook entry */
    ldr     r3, [r1]
    ldr     r1, =FON
    cmp     r3, r1
    bne     52f
    b       54f
53: ldr     r1, =FTAG
    ldr     r1, [r1]
    lsrs    r1, r1, #(FTAG_DUAL_BIT + 1)   /* a right shift by n leaves bit n-1 in C */
    bcc     52f
54: movs    r3, #(1 << CNT_DUAL_BIT)
    orrs    r2, r3
52: mov     r0, r2
    b       ml3x_sym_out
6:  cmp     r0, #S_ESP
    bhs     7f                      /* 13-15: sp at the fault */
    ldr     r2, =FSP
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_SP
    b       ml3x_sym_shift
7:  cmp     r0, #S_MINSP
    bhs     8f                      /* 16-18: sp at the last hook entry */
    ldr     r2, =ESP
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_ESP
    b       ml3x_sym_shift
8:  cmp     r0, #S_ICSR
    bhs     9f                      /* 19-21: lowest sp ever */
    ldr     r2, =MINSP
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_MINSP
    b       ml3x_sym_shift
9:  cmp     r0, #S_ICSR
    bne     10f                     /* 22: ICSR -> VECTACTIVE | ISRPENDING << 6 */
    ldr     r2, =FICSR
    ldr     r2, [r2]
    lsrs    r3, r2, #(ICSR_ISRPENDING_BIT + 1)   /* bit 22 ISRPENDING -> bit 0 (the bits above it must not leak into the symbol) */
    movs    r1, #1
    ands    r3, r1
    lsls    r3, r3, #SYM_ISRPENDING_BIT
    movs    r1, #EXC_MASK
    ands    r2, r1
    orrs    r2, r3
    mov     r0, r2
    b       ml3x_sym_out
10: cmp     r0, #S_APSR
    bne     11f                     /* 23: the stacked xPSR's flags N Z C V */
    ldr     r1, =FXPSR
    ldr     r2, [r1]
    lsrs    r2, r2, #XPSR_FLAGS_SHIFT
    b       ml3x_sym_one
11: cmp     r0, #S_PEND
    bne     12f                     /* 24: pending exception | debug enabled, captured at the fault */
    ldr     r1, =FPEND
    ldrb    r2, [r1]
    b       ml3x_sym_one
12: cmp     r0, #S_DFSR
    bne     13f                     /* 25: DFSR */
    ldr     r1, =FDFSR
    ldr     r2, [r1]
    b       ml3x_sym_one
13: cmp     r0, #S_R0
    bhs     14f                     /* 26-30: the flash word at the stacked PC */
    ldr     r2, =FINS
    ldr     r2, [r2]
    mov     r1, r0
    subs    r1, #S_INS
    b       ml3x_sym_shift
14: cmp     r0, #S_HOOKS
    bhs     15f                     /* 31-46: r0-r3, 4 symbols each */
    mov     r1, r0
    subs    r1, #S_R0               /* 0..15 */
    lsrs    r3, r1, #2              /* word index */
    lsls    r3, r3, #2              /* byte offset */
    ldr     r2, =FR0
    adds    r2, r2, r3
    ldr     r2, [r2]
    movs    r3, #(REG_SYMS - 1)
    ands    r1, r3                  /* k */
    b       ml3x_sym_shift
15: ldr     r1, =DIAG               /* 47-50: hook counter */
    ldr     r2, [r1, #HOOKS - DIAG]
    mov     r1, r0
    subs    r1, #S_HOOKS
ml3x_sym_shift:                     /* r2 = word, r1 = k */
    cmp     r1, #0
    beq     1f
    lsrs    r2, r2, #SYMBITS
    subs    r1, #1
    b       ml3x_sym_shift
1:  movs    r3, #((1 << SYMBITS) - 1)
    ands    r2, r3
    mov     r0, r2
ml3x_sym_one:                      /* r2 = the value of a one-symbol field: its bits above the symbol are dropped */
    movs    r3, #((1 << SYMBITS) - 1)
    ands    r2, r3
    mov     r0, r2
ml3x_sym_out:
    pop     {pc}
ml3x_p_sym:
    .ltorg

/* ================================================================== */
/* ml3x_mark: r0 = marker type ('D' / 'P' / 'C'), r1 = value -> two CC messages on channel 16
 * (CC 0x40 = type, CC 0x41 = value). Keeps r0-r3, r4-r7 and sp; r12 is whatever the stock
 * send function (FUN_0800DCF4, which ignores r0 and fans the 3 bytes out to its two outputs)
 * leaves in it, as after any stock call. */
    .global ml3x_mark
    .thumb_func
ml3x_mark:
    push    {r0, r1, r2, r3, lr}
    sub     sp, #(MARK_FRAME - 20) /* 32 B frame, sp 8-aligned for ml3x_tx; [sp] = type, [sp+4] = value */
    str     r0, [sp]
    str     r1, [sp, #4]
    movs    r0, #CCSTAT
    movs    r1, #CC0
    ldr     r2, [sp]
    bl      ml3x_tx
    movs    r0, #CCSTAT
    movs    r1, #(CC0 + 1)
    ldr     r2, [sp, #4]
    bl      ml3x_tx
    add     sp, #(MARK_FRAME - 20)
    pop     {r0, r1, r2, r3, pc}
ml3x_p_mark:
    .ltorg

/* ================================================================== */
/* ml3x_nmi: NMI vector target. On entry sp points at the exception frame, lr = EXC_RETURN.
 * No stack use, and not one read from our RAM before every byte of both blocks is written
 * (a read of never-written SRAM is what raised the NMI: doing it again here, inside the NMI
 * handler, would lock the core up). */
    .global ml3x_nmi
    .thumb_func
ml3x_nmi:
    ldr     r0, =SYSCFG_CFGR2
    ldr     r1, [r0]
    lsls    r1, r1, #(31 - PEF_BIT) /* bit 8 SRAM_PEF -> N */
    bpl     ml3x_fault              /* not an SRAM parity error: a real fault */
    ldr     r1, [r0]
    movs    r2, #1
    lsls    r2, r2, #PEF_BIT
    orrs    r1, r2
    str     r1, [r0]                /* SRAM_PEF is cleared by writing 1; every other bit gets what it had */
    ldr     r1, =DIAG               /* the black box block */
    movs    r2, #0
    adds    r1, #DIAGLEN - 4
    movs    r3, #DIAGLEN / 4
0:  str     r2, [r1]                /* DIAG+148 .. DIAG+0 */
    subs    r1, #4
    subs    r3, #1
    bne     0b                      /* r1 = DIAG - 4 now */
    adds    r1, #4                  /* DIAG */
    ldr     r2, =DIAGM
    str     r2, [r1]
    movs    r2, #1
    str     r2, [r1, #(PFLAG - DIAG)]   /* the record then says 'r' */
    lsls    r2, r2, #(PARITY_COPIES - 1) /* PROD = PARITY_COPIES: 1 << 1 (the layout pins PARITY_COPIES = 2) */
    adds    r1, #(RECS - DIAG)
    strh    r2, [r1, #(PROD - RECS)]     /* two copies */
    ldr     r1, =ST                 /* the state block: what ml3x_st writes on its first use */
    ldr     r2, =STMAGIC
    str     r2, [r1]
    movs    r2, #0
    movs    r3, #ST_ZERO_WORDS
    adds    r1, #(POPEND - ST)
0:  str     r2, [r1]                /* POPEND .. ST+8 */
    subs    r1, #4
    subs    r3, #1
    bne     0b                      /* ends with r1 = ST+4 */
    ldr     r2, =FOFF
    str     r2, [r1]
    bx      lr                      /* exception return: the interrupted load runs again */
ml3x_p_nmi:
    .ltorg

/* ================================================================== */
/* ml3x_fault: HardFault vector target (and NMI that is not a parity error). On entry sp points
 * at the exception frame {r0, r1, r2, r3, r12, lr, pc, xPSR}, lr = EXC_RETURN. No stack use
 * (sp may be invalid). */
    .global ml3x_fault
    .thumb_func
ml3x_fault:
    mov     r1, lr
    ldr     r0, =FEXC
    str     r1, [r0]                /* EXC_RETURN */
    mov     r1, sp
    ldr     r0, =F_PC
    ldr     r2, [r1, #X_PC]         /* stacked PC */
    str     r2, [r0]
    ldr     r0, =FLR
    ldr     r2, [r1, #X_LR]         /* stacked LR */
    str     r2, [r0]
    ldr     r0, =FXPSR
    ldr     r2, [r1, #X_PSR]        /* stacked xPSR */
    str     r2, [r0]
    ldr     r0, =FR0
    ldr     r2, [r1, #X_R0]
    str     r2, [r0]
    ldr     r2, [r1, #(X_R0 + 4)]
    str     r2, [r0, #(FR1 - FR0)]
    ldr     r2, [r1, #(X_R0 + 8)]
    str     r2, [r0, #(FR2 - FR0)]
    ldr     r2, [r1, #(X_R0 + 12)]
    str     r2, [r0, #(FR3 - FR0)]
    ldr     r2, [r1, #X_R12]        /* r12 */
    str     r2, [r0, #(FR12 - FR0)]
    ldr     r0, =FSP
    str     r1, [r0]                /* SP at the fault (= the frame) */
    ldr     r0, =FTAG
    ldr     r2, =TAG
    ldrb    r2, [r2]                /* last tag */
    ldr     r1, =ST4
    ldr     r1, [r1]                /* dual keyboard flags word (the probe overwrites DIAG+56 at every hook) */
    ldr     r3, =FON
    cmp     r1, r3
    bne     1f
    movs    r1, #1
    lsls    r1, r1, #FTAG_DUAL_BIT
    orrs    r2, r1                  /* bit 8 = dual keyboard was on at the fault */
1:  str     r2, [r0]
    ldr     r0, =FICSR
    ldr     r2, =ICSR
    ldr     r2, [r2]
    str     r2, [r0]
    lsrs    r2, r2, #ICSR_VECTPENDING_BIT   /* VECTPENDING -> bits 0..5 (the bits above it must not leak into the symbol) */
    movs    r1, #EXC_MASK
    ands    r2, r1
    ldr     r1, =DHCSR
    ldr     r1, [r1]
    lsls    r1, r1, #PEND_DBG_BIT    /* DHCSR.C_DEBUGEN -> bit 6 */
    movs    r3, #(1 << PEND_DBG_BIT)
    ands    r1, r3
    orrs    r2, r1
    ldr     r1, =TAG
    strb    r2, [r1, #(FPEND - TAG)]
    ldr     r0, =FDFSR
    ldr     r2, =DFSR
    ldr     r2, [r2]
    str     r2, [r0]
    ldr     r0, =F_PC
    ldr     r2, [r0]                /* the stacked PC */
    lsrs    r3, r2, #INS_SHIFT      /* the id of the 256 KB region the PC is in */
    movs    r1, #1
    lsls    r1, r1, #INS_ID_SHIFT   /* the flash: FLASH_BASE >> INS_SHIFT */
    cmp     r3, r1
    bne     4f                      /* outside the flash: no read (this handler must not fault) */
    lsrs    r2, r2, #INS_ALIGN_SHIFT
    lsls    r2, r2, #INS_ALIGN_SHIFT   /* down to the word the PC is in (low 2 bits cleared) */
    ldr     r2, [r2]                /* what the device really has there */
    b       5f
4:  ldr     r2, =INS_NONE
5:  ldr     r0, =FINS
    str     r2, [r0]
    ldr     r0, =FCNT
    ldr     r2, [r0]
    adds    r2, #1
    str     r2, [r0]
    ldr     r0, =DIAG
    ldr     r2, [r0]
    ldr     r1, =DIAGM
    cmp     r2, r1
    beq     3f                      /* the block was initialised */
    str     r1, [r0]                /* a fault before any hook ran: the minimum, so the record survives the reset */
    movs    r2, #0
    str     r2, [r0, #HOOKS - DIAG]
    str     r2, [r0, #MINSP - DIAG]
    str     r2, [r0, #ESP - DIAG]
    str     r2, [r0, #RECS - DIAG]
    str     r2, [r0, #PFLAG - DIAG]
    str     r2, [r0, #LASTTICK - DIAG]
    str     r2, [r0, #CUR - DIAG]       /* no copy in progress */
    strb    r2, [r0, #TAG - DIAG]       /* no hook yet: tag 0 (the tag symbol must stay below 0x80); a byte store: DIAG+9 is the
                                         * pending exception | debug enable this very handler has just recorded */
    str     r2, [r0, #FTAG - DIAG]      /* ... and the record's copy of it */
    movs    r2, #ECHO_COPIES
    str     r2, [r0, #ECHOP - DIAG]     /* the echo record too (two copies), after the fault copies */
3:  ldr     r1, =CURSOR
    movs    r2, #0
    strh    r2, [r1]                /* the next report starts a copy */
    ldr     r1, =FAULM
    str     r1, [r0, #(FPC - DIAG)] /* the newest fault replaces an older record (written last) */
    ldr     r0, =FAULTP
    movs    r2, #FAULT_COPIES
    strh    r2, [r0]                /* two copies of the fault record first, whatever was still pending */
    ldr     r2, =FOFF
    ldr     r1, =ST4
    str     r2, [r1]                 /* dual keyboard off after the reset */
    ldr     r2, =SYSRST
    ldr     r1, =AIRCR
    str     r2, [r1]
    dsb     sy
1:  b       1b
ml3x_p_fault:
    .ltorg

/* ================================================================== */
/* The echo record's sources: the six hook sites and five flash ranges {start, end}. The
 * last range ends at the end of the image (ml3x_ext_end, from the linker script). */
    .section .rodata.ml3x_diag, "a"
    .global ml3x_echo_tab
ml3x_echo_tab:
    .include "ml3x_echo.inc"              /* generated: the hook sites of SITES + the flash ranges */

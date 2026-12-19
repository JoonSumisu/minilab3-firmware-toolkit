/* Link the extension modules at the first free byte after the official payload:
 *   page 110 tail, 0x0803717C..0x080377FF (verified writable since ext1; 1668 B):
 *     .text.ml3x        ml3x_chordsel.S (cs1: automatic chord selection), code then read-only data
 *     .text.ml3x_dual   ml3x_dual.S (dual keyboard mode), hooks and helpers
 *   page 112, 0x08038000.. (cs11: the dual keyboard code outgrew the first 2 KB of page 111, first written with cs11; 2048 B):
 *     .text.ml3x_diag   ml3x_diag.S (black box: probe + fault handler + echo record), code,
 *     .text.ml3x_chord  ml3x_dual.S: the chord builder / note sender (does not fit in the
 *                       page 110 tail since cs7; a bl reaches either way),
 *                       then .rodata.ml3x_diag (the echo record's address table), then
 *                       .rodata.ml3x_dual (the dual keyboard strings and tables)
 * ml3x_ext_end = the first byte after the image (the last echo range ends there).
 *   page 113, 0x08038800.. (cs14: the extension outgrew page 112; first written with cs14; L.PAGE_END = 0x08039000)
 * Everything must end before 0x08039000 (L.PAGE_END; app parameter storage starts at 0x0803B800). */
ENTRY(ml3x_enc12)
SECTIONS
{
    . = 0x0803717C;
    .text : { *(.text.ml3x) *(.rodata.ml3x) *(.text.ml3x_dual) }
    ml3x_text_end = ADDR(.text) + SIZEOF(.text);
    . = 0x08038000;
    .text.ml3x_diag : {
        *(.text.ml3x_diag)
        ml3x_chord_section = .;      /* first byte of the chord code (build.py: == ml3x_tx, its first function) */
        *(.text.ml3x_chord)
        *(.rodata.ml3x_diag)
        *(.rodata.ml3x_dual)
    }
    ml3x_ext_end = ADDR(.text.ml3x_diag) + SIZEOF(.text.ml3x_diag);
    /DISCARD/ : { *(.ARM.attributes*) *(.comment*) *(.eh_frame*) }
}

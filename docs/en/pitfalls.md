# Rules and pitfalls

Every item on this page cost time -- some of them days. The rules in part A are not negotiable (for
humans and for AI agents alike); part B is what the firmware and the tools do when you are not looking;
part C lists routes that were tried and are closed, so that nobody tries them again.

[中文版](../zh-CN/pitfalls.md)

## A. Rules

1. **The bootloader area is never written.** `0x08000000..0x080087FF`. Every image starts at `0x08008800`
   by construction; no tool here writes below that.
2. **An image never reaches `0x0803B800`.** From there on the device keeps its own data and erases whole
   pages when it saves; an image that reaches into it is erased under itself. `tools/build_patch.py` and
   the layout refuse.
3. **Only images that passed every gate get flashed.** `tools/build.py` writes the `.verified` stamp
   after the static checks and the emulator; `tools/flash.py` refuses an extended image without it.
   `--unverified` exists for images that did not come out of `build.py` -- and is a decision, not a
   workaround.
4. **Flashing is an explicit decision.** An extended image is not what Arturia ships; `--extended` is
   how the person at the keyboard says so. An AI agent never flashes unless the user asked for it in so
   many words.
5. **After every flash: unplug and replug** (see B1). After a rejected image the bootloader is still
   fine; flash the stock image (`tools/flash.py firmware/fw1_official.bin`) to prove it.
6. **The way back always exists:** hold **Shift + Hold**, plug in the USB cable -- the bootloader starts,
   whatever is in the application area.
7. **Only fw1 2.0 build 1466.** Every stock address belongs to that build. Another version needs a new
   analysis, not new patience.
8. **Our code runs in thread context only.** Nothing that we add sends MIDI, takes the stock's locks or
   touches the stock's state from an interrupt or exception handler. The only vectors we replace are NMI
   and HardFault, and those only record and reset (B3).
9. **One source of truth.** A number that two files share lives in `tools/ml3x_layout.py`. No bare
   layout number in a `.S` file, no hand-edited include file, no `.equ` that overrides a layout constant.
   The gates enforce it; do not work around them.
10. **Never commit firmware or images.** Arturia's firmware is theirs; `firmware/` and `build/` are
    ignored by git on purpose.
11. **Leave these alone:** the bootloader's vendor requests 3 and 4; SysEx message type `0x07` (factory
    reset); the stock's Shift + pad 3 (program cycle); page `0x0803F000`.
12. **While the mutation test runs, the sources are not yours.** It rewrites them mutant by mutant and
    restores them at the end; do not edit, build or flash in the meantime.

## B. Pitfalls

### B1. Bootloader and flashing

* **Byte 10 of the header is the payload checksum** (`(-sum(payload)) & 0xFF`), byte 63 the header
  checksum. Before that was understood, images were "balanced" so that the byte sum stayed equal -- and
  the balancing produced three false rules that are still worth knowing as false: *a position whitelist*
  (only certain regions may change), *at most 6 bytes per double word*, *a VID whitelist*. None exists.
  Change what you like, run `tools/fixhdr.py`.
* **The first start after a download is frozen until the cable is replugged** (on the development unit,
  every time): knobs, keys and display dead, the main loop running, no fault recorded. Cause unknown.
  This is why rule 5 exists.
* **A rejected download does not poison the bootloader.** The next download in the same session works.
* **The bootloader erases the last flash page first** (the page with the "image valid" mark). A download
  that is interrupted leaves a device without a mark: Shift + Hold, plug in, flash again.
* **The emulator passed a hook form that faulted on the device.** Hooks that replaced a stock function's
  entry with `b.w` ran fine in Unicorn and HardFaulted on the unit, before one of our instructions had
  executed. The `bl`-after-prologue form has never failed. Do not "simplify" a hook back; the verifier
  pins the form.

### B2. The stock firmware

* **Encoders deliver deltas.** The value at the control hub is a signed per-event increment, several
  events per detent. Reading it as a position takes every twitch for a step; hence the 150 ms step window.
* **Shift is decided after the hub.** The split into "Shift combo" and "plain knob" happens inside the
  stock function, after our hook. If the hook sits further down (in the plain-knob function, as the first
  versions did), Shift + knob events never arrive.
* **Pad ids are `0x1E..0x25`, LED index = id - 0x1A.** A version used `0x1C..0x23`: pads 1 and 2 stayed
  stock, pads 7 and 8 sent stock notes, and pad n played the chord of pad n - 2.
* **The pad LEDs are lit by the stock's two LED functions** (colour, set) plus the stock's "pad held"
  bit. Setting the LED object's latch bits does nothing visible. The stock's LED refresh runs on every
  key event and needs that held bit, or a held pad goes dark.
* **A release for a pad we did not press belongs to the stock** (the pad was held when the mode was
  entered); the stock owns that Note Off.
* **The stock's two "activity" calls are not made for pads we take over** (they reset an editor
  sub-state and restart the display's sleep timer): a pad in dual mode does not wake the display.
* **The stock draws its knob page over any popup.** The page is drawn in the plain-knob function; an
  event swallowed in the hub never reaches it. After one of our popups every knob event is swallowed for
  two seconds (`HOLD_MS`), or the popup flashes away.
* **The current program is the parameter `P[1]` at `0x20001284`, not `S[1]`.** `S[1]` is a copy that is
  not refreshed when the program is switched over MIDI. A mode keyed on `S[1]` does not come on.
* **The stock's chord / arpeggiator pad mode can be left on** when dual mode is entered: then pads do
  both. Dual mode forces it off (`FUN_08021288(obj, 0)`); when dual is off, the hooks write pad mode 0.
* **The stock sends CC on channel 16 too** (knob 1, absolute, CC `0x4A`), right inside the black box's
  CC range. The listener filters by burst timing.
* **User-program parameters are one set of RAM arrays.** Writes over SysEx land in one slot whichever
  program is shown; the display's program name does not follow a MIDI program change.

### B3. Interrupts and exceptions

* **Sending MIDI from a SysTick handler exhausted the stack.** The main-line stack had ~1 KB of headroom
  at the hook sites; a few nested calls from the tick interrupt put `sp` at `0x20000000` (the signature of
  a fault record with `sp = 0x20000000` is stack exhaustion). Deferring the send through the PendSV
  vector instead produced a device that came up frozen after every flash. Both were removed. Rule 8.
* **A Cortex-M0+ has no CFSR, HFSR or BFAR** -- they read as 0 and say nothing. `DFSR` is the only
  register that tells a debug event from a real fault; that is all a fault record can hold, plus the
  flash word at the stacked PC.
* **SRAM that was never written may fail a parity check** if the option bit `RAM_PARITY_CHECK` is 0 (it
  is programmed by ST; unknown for a given unit). Reading our blocks before writing them is why the NMI
  handler exists: it clears `SRAM_PEF` and writes both blocks from scratch.

### B4. ARMv6-M assembly

* **`sp` is a multiple of 8 at every call boundary.** Three of the hooks are entered with `sp ≡ 0`,
  the play-engine hook with `sp ≡ 4` (its stock prologue reserves 20 bytes) and must build a frame that
  is `4 (mod 8)` first, as the stock body does. The verifier checks the frame sizes; the emulator compares
  `sp` against the stock run.
* **Calls clobber `r0-r3` and `r12`.** The classic: lighting an LED and then using `r2` as the velocity.
  The verifier's register check rejects reading any of them after a call unless rewritten -- even in
  `muls r2, r3`. The probe and the report functions are the two documented exceptions.
* **v6-M cannot `pop {lr}`.** Pop into a low register and `bx` it.
* **Thumb-1 immediate limits:** byte and halfword offsets in load / store go up to +31; the verifier
  counts stack slots from the hook entry so that `[sp,#N]` always means the same thing.
* **A short `b` does not cross sections.** Code in the page-110 tail cannot `b` to code in page 111:
  the reference uses trampolines (`ml3x_k_str1: b ml3x_k_mode`).
* **Literal pools must be within 1 KB ahead** of the `ldr` that uses them: the sources place `.ltorg`
  deliberately; growing a function can push its pool out of reach (the assembler says so).
* **`lsls r, #1 ; lsrs r, #1` does not clear bit 7** -- in a 32-bit register the shifted-out bit comes
  back. Use 25.
* **An unaligned `ldrh` / `ldrsh` is a HardFault** on this core (it has no unaligned access for
  halfwords). Use `ldrb` twice.

### B5. The tools

* **Stale bytecode.** A source changed twice within one second back to the same size keeps its old
  `.pyc`; `build.py` deletes `__pycache__` first. If something behaves as if your edit were not there,
  delete the directory.
* **The mutation table is tied to the source text.** Every "original" in `tools/mutate.py` must occur
  exactly once. After changing a source run `python3 tools/mutate.py --check` before the real run; a
  failed anchor stops the run and leaves the image deleted (rebuild).
* **`GOOD` in `tools/mutate.py` is the sha256 of the image the sources build now.** Whenever the layout,
  the sources or the linker script change, rebuild and update it -- that is the point: the mutation run
  must end with "same as before the mutations".
* **The emulator is a model of the core, not of the device.** It proves our code's logic against the
  stock bytes; it cannot prove that a hook *form* survives on the silicon (B1), nor anything about USB,
  the display or the LEDs.
* **Python output of the tools is partly Chinese** (the gates' messages). The exit code and the lines
  starting with `!!` are what matter; the README tells you what a passing run looks like.

## C. Closed routes

* **SWD / the debug port.** On retail units the debug port is disabled at the option-byte level
  (read protection level 1 together with the boot lock: the reference manual's wording is that the debug
  capabilities are stopped and there is no way to recover them). Every attach, under reset or not, got no
  acknowledgement; the pins were confirmed by independent measurements. Closed -- no probe, no trace
  tool, no voltage glitching was attempted, and none is part of this toolkit.
* **Reading the flash over USB DFU.** The bootloader's "set address" request accepts nothing below the
  application; upload is not implemented. The bootloader image was obtained another way (a patched
  application with a peek primitive); the tools for that are not part of this repository.
* **Flashing a modified image through Arturia's MIDI Control Center.** Not needed: the bootloader's own
  protocol is simple and is what `tools/flash.py` speaks.
* **The application writing its own program area.** The stock firmware has exactly one flash write
  routine (`page_write`, `0x080152AC`), reached from four save functions with seven hard-coded addresses
  (`0x0803B800` to `0x0803F000`); no SysEx message can put another address into it.

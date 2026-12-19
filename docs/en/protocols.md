# Protocols: bootloader (DFU) and MIDI SysEx ("P42")

[中文版](../zh-CN/protocols.md)

## 1. USB identities

| State | VID:PID | How to tell it |
|---|---|---|
| stock application running | `1C75:020B` | several interfaces; its MIDI ports are named "Minilab3 MIDI", "Minilab3 DIN THRU", "Minilab3 MCU/HUI", "Minilab3 ALV" |
| bootloader (DFU) running | `1C75:020B` | exactly one interface, class `0xFE`, with a DFU functional descriptor (wTransferSize = 64 on the unit tested) |

Both use the same VID:PID, so tools tell them apart by the interfaces (`dfu.mode()` in `tools/dfu.py`).

**Starting the bootloader whatever the application does:** unplug, hold **Shift + Hold**, plug in. The
bootloader waits in DFU until an image was accepted and it is told to start it. This is the recovery
path: a bad image can leave the application dead, never the bootloader.

## 2. The download (what `tools/flash.py` does)

All requests go to interface 0: class requests, `bmRequestType` `0x21` (host to device) / `0xA1` (device
to host). The sequence is the one Arturia's MIDI Control Center uses.

| Request | Value | Meaning |
|---|---|---|
| 0xF2 | -- | application: soft reset into the bootloader |
| 0xF3 | -- | bootloader: start the application |
| 0xF4 | wValue = image number (0) | bootloader: begin an image |
| 1 `DFU_DNLOAD` | wValue = block number, data = block | one block of the image (header first) |
| 3 `DFU_GETSTATUS` | -- | 6 bytes: bStatus, bwPollTimeout (3 bytes, µs), bState, iString |
| 4 `DFU_CLRSTATUS` | -- | leave dfuERROR |

```
wait for dfuIDLE (bState 2; dfuERROR -> DFU_CLRSTATUS)
0xF4
for every block of wTransferSize bytes:
    DFU_DNLOAD(block number, data)
    DFU_GETSTATUS, and again while bState == dfuDNBUSY (4), waiting bwPollTimeout
DFU_DNLOAD(block number = number of blocks, no data)          <- end of file
DFU_GETSTATUS until the manifest phase is over (states 3, 5..9 -> wait)
last answer = (bStatus, bwPollTimeout, bState, iString)
```

* **bStatus 0 or 2:** accepted. The bootloader stays in DFU; `0xF3` starts the application.
* **bStatus 10:** rejected (see [internals](internals.md), section 3, for what it checks). The bootloader
  does not keep a grudge: the next download works without unplugging.
* **No final answer at all:** the bootloader is wedged. Unplug and replug; the flash was not touched.

A 197 KB image takes about 36 seconds. The bootloader erases the last flash page (the one with the
"image valid" mark) before it writes, so an interrupted download leaves a device without a valid mark --
which is exactly the case the Shift + Hold start is for.

**Do not send the bootloader's other vendor requests (3 and 4: set address / read back).** They were only
used to try to read the bootloader out, and they refuse every interesting address. Nothing here needs them.

**After every flash: unplug and replug.** On the development unit the first start after a download comes
up with dead knobs and a dead display while the main loop keeps running; the replug fixes it every time.
The cause is not known (suspicion: the bootloader jumps into the application instead of resetting the
chip). `tools/flash.py` prints this reminder.

## 3. MIDI: the SysEx parameter protocol ("P42")

On the port "Minilab3 MIDI" the application accepts System Exclusive frames

```
F0 00 20 6B 7F 42 <payload> F7
```

`tools/p42.py` sends and receives them. `payload[0]` is the message type; the stock dispatcher
(`FUN_08012064`) has a jump table for it:

| Type | Meaning |
|---|---|
| `0x20` | read a parameter / select a program |
| `0x21` | write a parameter (stored in the device at once; survives a power cycle) |
| `0x04` | template commands (save a template with a name, apply) |
| `0x03` | read a string |
| `0x07` | **factory reset -- never send this** |

Frames that were used and verified on a unit (fw 1.2.0):

| Payload | Effect |
|---|---|
| `20 <page> <bank> <index> 00` | read: answers with the low byte of the 16-bit value at `0x20000F14 + 2*(index + 128*bank)` |
| `21 <page> 40 <c> <r> <value>` | write one parameter (control `c`, register `r`) |
| `20 03 40 00 00` | select user program 1 (`20 01..` Arturia, `20 02..` DAW, `20 04..` user program 2) |
| `04 00 20 3F <name> 00` | save the template into the current user program under `<name>` |
| `21 08 40 <idx> 00 00` | make user program (idx - 0x11 + 1) exist (flag in page 08; it is 0 when the program exists) |
| `05 ..` | no operation |

Things that bite (all observed):

* **Writes always go into one user-program slot**, whichever program the display shows (page `03` = user
  program 1, page `04` = user program 2). Select the program first, then write, then save.
* **Names must be unique.** Two programs with the same name confuse the program cycle.
* **The display does not refresh the program name after a MIDI program change.**
* **A user program that does not exist is skipped** by the program cycle (Shift + pad 3).
* P42 read-back is not always a faithful mirror of what the knobs act on; when in doubt, look at what the
  device actually sends.

## 4. What the extension sends

The reference extension reports over the "Minilab3 MIDI" port with CC messages on **channel 16**
(status `0xBF`):

* **Markers** (two CCs each): CC number `0x40` carries a letter, `0x41` the value.

  | Letter | Meaning | Value |
  |---|---|---|
  | `D` | dual keyboard switched on / off | 1 / 0 |
  | `P` | pad octave | octave + 4 |
  | `C` | chord type | 1..13 |
  | `I` | inversion | 0..2 |
  | `N` | notes per chord | 2..5 |
  | `K` | keyboard octave | octave + 4 |
  | `T` | transpose | semitones + 12 |
  | `V` | pad velocity | 1..127 |
  | `S` | scale mode | 0..7 |

* **Black-box records:** 51 seven-bit symbols, CC number `0x40 + index`, value = symbol, 12 per report;
  see [internals](internals.md), section 8, and the header of `src/ml3x_diag.S`.

The stock firmware sends its own CCs on channel 16 too: knob 1 as absolute CC `0x4A` (values 5..47), one
message at a time. That lies inside the record range (`0x40..0x72`), so `tools/mididump.py` drops a
channel-16 CC that is neither the first of a burst nor within 15 ms of a previous one.

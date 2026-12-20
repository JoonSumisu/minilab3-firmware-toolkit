# MiniLab 3 Firmware Toolkit

**Build your own features into the Arturia MiniLab 3 firmware.** Chord pads with seven scale modes, eight
knobs with functions you choose, popups on the display, a flight recorder that reports over USB MIDI -- on
the stock firmware, with a toolchain that refuses to produce a wrong image.

[中文说明](README.zh-CN.md) · Documentation: [English](docs/en/) · [中文](docs/zh-CN/) · [For AI agents](AGENTS.md)

## What this is

The MiniLab 3 is a 25-key USB MIDI controller with eight pads and eight endless encoders, built around an
STM32G0B0 (Cortex-M0+). Its firmware has a "chord" pad mode, and that is all you can make of the pads.
This repository is the result of reverse-engineering that firmware:

* **a way to add code to it**: a few hundred lines of Thumb assembly, linked into free flash behind the
  stock application and hooked into six places where the stock firmware handles events (knobs, buttons,
  pads, Shift + pad, keys, chord loading). The stock code itself is not changed anywhere else, and the bootloader is never touched.
* **a way to know it is right before it reaches the device**: a single-source layout module, a static
  verifier with 2,537 checks, an emulator that runs the final image and compares 12,799 results with a
  Python model, and a mutation test with 104 planted mistakes that all have to be caught.
* **a way to flash it**: the bootloader's own USB DFU protocol, in plain Python over libusb.
* **a flight recorder on the device**: every fault is recorded with its exact address and reported as
  MIDI messages after the reset; an echo record proves the device executes the image you flashed.
* **the map**: flash layout, image header, what the bootloader checks, the RAM state object, the event
  flow, the SysEx parameter protocol, every pitfall that cost a day -- written down.

The reference feature shows all of it in working code:

| | Dual Keyboard (in user program 1) |
|---|---|
| Pads 1-7 | the diatonic chords of the current key (13 chord types, 2-5 notes, three inversions) |
| Pad 8 | pad 1's chord one octave up |
| Keyboard | single notes |
| Knob 1 | transpose |
| Knob 2 / main encoder | chord type |
| Knob 3 / 4 | inversion / notes per chord |
| Knob 5 / 6 | pad octave / keyboard octave |
| Knob 7 | scale mode: Type, Ionian, Dorian, Phrygian, Lydian, Mixolydian, Aeolian, Locrian (same tonic) |
| Knob 8 | pad velocity |
| Display | a two-line popup for every change |

## Quick start

```bash
git clone https://github.com/JoonSumisu/minilab3-firmware-toolkit.git
cd minilab3-firmware-toolkit
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt

# 1. the stock firmware (yours to download: Arturia's support page, "Firmware 1.2.0")
python3 tools/extract_fw.py ~/Downloads/minilab-3_Firmware_Update_1.2.0.mnl3

# 2. build: all gates must pass (~5 min)  ->  build/fw1_dual.bin + .verified
python3 tools/build.py

# 3. flash (the MiniLab 3 plugged in, running the stock application) -- then unplug and replug
python3 tools/flash.py build/fw1_dual.bin --extended --check
python3 tools/flash.py build/fw1_dual.bin --extended

# 4. watch what the device says
python3 tools/mididump.py
```

The mode lives in **user program 1** (Shift + pad 3 cycles Arturia -> DAW -> user program 1). If your
MiniLab 3 has no user program yet, save one into it with Arturia's MIDI Control Center first.
Step by step, with the way back to stock: [Getting started](docs/en/getting-started.md) ·
[入门](docs/zh-CN/getting-started.md).

You need Python 3.9+, the GNU Arm toolchain (`brew install arm-none-eabi-gcc` / `apt install
binutils-arm-none-eabi`) and libusb (`brew install libusb` / `apt install libusb-1.0-0`).

## How it works

```
        tools/ml3x_layout.py            every shared number, once
          |  generates build/gen/*.inc  (each constant with a guard)
          v
src/ml3x_chordsel.S ─┐
src/ml3x_dual.S      ├─ as, ld, objcopy ──> 6 KB of Thumb code + data at 0x0803717C (free flash)
src/ml3x_diag.S     ─┘
          |
          v
tools/build_patch.py   official image + nine 4-byte patches + the extension; header checksums repaired
          |
          v
gate 2  tools/verify.py    2,537 static checks: hooks decoded from the final bytes, original bytes guarded,
                           every literal and branch in range, registers not read after calls, stack slots
                           accounted for, the chord rules recomputed in Python, strong control on the sources
gate 3  tools/emu.py       the final image in Unicorn (Cortex-M0): pass paths end exactly like the stock
                           run (registers, stack, whole RAM); the mode's behaviour against the model
gate 4  the .verified stamp (sha256 of the image and of every source) -- without it, flash.py refuses
          |
          v
tools/flash.py   application --0xF2--> bootloader --> 64-byte blocks --> accepted --0xF3--> application
```

Nothing of this needs the firmware's source code, a debugger or a programmer: the debug port of a retail
unit is disabled and the bootloader is read-protected, but the bootloader happily accepts a repaired
image over USB.

## Repository layout

```
AGENTS.md  AGENTS.zh-CN.md     how to work here (for AI agents: rules, workflow, definition of done)
README.md  README.zh-CN.md
src/                          the extension: ml3x_chordsel.S, ml3x_dual.S, ml3x_diag.S, ml3x.ld
tools/
  ml3x_layout.py              single source of truth (layout, hook sites, record format, knob fields)
  build.py  build_patch.py  fixhdr.py  ml3x_stamp.py       build + gates + stamp
  verify.py  emu.py  mutate.py  ml3record.py               static checks, emulator, mutation test, record decoding
  extract_fw.py  flash.py  dfu.py  mididump.py  p42.py     firmware, flashing, listener, SysEx
  disasm.py  faultdecode.py  stock_functions.csv  litscan.json   reading the stock code
docs/en/  docs/zh-CN/         internals, protocols, pitfalls, reference-dual, getting-started, tutorial
firmware/                     the stock firmware you supply (never committed)
build/                        images, stamps, generated include files (never committed)
```

## Documentation

| | English | 中文 |
|---|---|---|
| First steps, flashing, recovery | [Getting started](docs/en/getting-started.md) | [入门](docs/zh-CN/getting-started.md) |
| Flash map, image header, RAM, event flow, hooks | [Inside the MiniLab 3](docs/en/internals.md) | [设备内部结构](docs/zh-CN/internals.md) |
| Bootloader DFU, SysEx ("P42"), what the extension sends | [Protocols](docs/en/protocols.md) | [协议](docs/zh-CN/protocols.md) |
| Rules, pitfalls, closed routes | [Rules and pitfalls](docs/en/pitfalls.md) | [规则与坑](docs/zh-CN/pitfalls.md) |
| The reference feature | [Dual Keyboard](docs/en/reference-dual.md) | [Dual 参考实现](docs/zh-CN/reference-dual.md) |
| Add a function to a knob, step by step | [Tutorial](docs/en/tutorial-adding-a-feature.md) | [教程](docs/zh-CN/tutorial-adding-a-feature.md) |
| Working in this repository with an AI agent | [AGENTS.md](AGENTS.md) | [AGENTS.zh-CN.md](AGENTS.zh-CN.md) |

## Status

* **Verified on hardware:** the reference code ran on one MiniLab 3 with firmware 1.2.0 through sixteen
  development versions -- pads, knobs, popups, markers, the flight recorder. Two things are known about
  that unit: the first start after a flash is frozen until the USB cable is replugged, and every download
  of the longer image was accepted by the bootloader.
* **Not yet on hardware:** the image this repository builds keeps the stock USB identity; it differs from
  the last development image in 8 bytes and the code is identical. It passed every gate. Please report
  how it behaves on your unit.
* **Platforms:** macOS (Apple Silicon) is what it was developed on. The tools have nothing
  macOS-specific; Linux is expected to work and was not tried; Windows was not tried.
* **Firmware versions:** 1.2.0 only (fw1 build 1466, checked by sha256).

## Safety

The bootloader is never written and the way back always exists: hold **Shift + Hold** and plug in the USB
cable to start the bootloader whatever is in the application area, then
`python3 tools/flash.py firmware/fw1_official.bin`. The rules that keep it that way are in
[pitfalls, part A](docs/en/pitfalls.md). Still: this writes firmware that Arturia did not sign; it is your
device and your decision.

## Contributing

Ideas that fit the pattern of the reference: more chord types, latch, an arpeggiator of our own, a
velocity curve, other scales, a second mode on user program 2. Read [AGENTS.md](AGENTS.md) first -- it is
written for AI agents and works for people too. Documentation is maintained in English and Chinese; keep
both in step.

## Acknowledgements

This stands on what the community did with this controller and with other Arturia instruments before it:

* [matttturnbull/minilab3](https://github.com/matttturnbull/minilab3) -- "Resources and hacks for Arturia
  MiniLab 3 MIDI controller": the earlier project on this device (an Ableton Live control surface).
* [gbryant/microfreak-emu](https://github.com/gbryant/microfreak-emu) and its sibling `microfreak-tools` --
  research on the Arturia MicroFreak's firmware and bootloader, with a `peek` command that reads the
  bootloader out of the instrument: the same idea as the read-out used to analyse this device's bootloader.

Built on Capstone, Unicorn, the GNU Arm toolchain, libusb and python-rtmidi.

## Disclaimer and license

Not affiliated with, endorsed by or supported by Arturia. "Arturia" and "MiniLab" are trademarks of
Arturia. Arturia's firmware is copyrighted by Arturia and is not part of this repository; you need to
obtain it from Arturia yourself.

The code and documentation in this repository are MIT licensed (see [LICENSE](LICENSE)).

# Getting started

Ten minutes from a clone to a MiniLab 3 whose pads play chords. [中文版](../zh-CN/getting-started.md)

## What you need

* **A MiniLab 3 with firmware 1.2.0.** Every stock address in this repository belongs to that version
  (fw1 build 1466). `tools/extract_fw.py` checks it by sha256.
* **Python 3.9 or newer** (developed on 3.15) with `requirements.txt` installed in a virtual environment.
* **The GNU Arm toolchain** (`arm-none-eabi-as`, `-ld`, `-objcopy`, `-nm`): macOS
  `brew install arm-none-eabi-gcc`, Debian / Ubuntu `apt install binutils-arm-none-eabi`. If it is not on
  the PATH, point `$ML3X_TOOLCHAIN` at the directory that holds `bin/`.
* **libusb 1.0** for flashing: macOS `brew install libusb`, Debian / Ubuntu `apt install libusb-1.0-0`.

Tested on macOS (Apple Silicon). The tools use nothing macOS-specific; Linux should work and has not been
tried. On Windows the bootloader needs a libusb-compatible driver (WinUSB) for its interface -- not tried.

## 1. Get the stock firmware

Download **Firmware 1.2.0** for the MiniLab 3 from Arturia's support page
(<https://www.arturia.com/support/downloads-manuals/product/minilab-3>) and unpack it:

```bash
python3 tools/extract_fw.py ~/Downloads/minilab-3_Firmware_Update_1.2.0.mnl3
```

This writes `firmware/fw1_official.bin` and refuses anything that is not fw1 build 1466. The firmware is
Arturia's; it stays on your disk and is never committed (`firmware/` is in `.gitignore`).

## 2. Build

```bash
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
python3 tools/build.py
```

About five minutes (the emulator is the long part). A passing run ends with

```
== all gates passed: fw1_dual.bin (197184 B) sha256 8e59f3e2042fe477a8daac7b9476c831942adf8dbd319d4de0216f8777214b0e
   stamp fw1_dual.bin.verified
```

and leaves `build/fw1_dual.bin` plus its stamp. The build's output is partly Chinese; what matters is the
exit code (0) and that last line. A failing gate prints `!! gate failed ...`, exits non-zero and leaves
**no** image behind.

## 3. Flash (your decision)

Plug the MiniLab 3 in (it should be running the stock application). Check the image offline, then flash:

```bash
python3 tools/flash.py build/fw1_dual.bin --extended --check    # offline only: header, length, stamp
python3 tools/flash.py build/fw1_dual.bin --extended            # flash it
```

`--extended` is needed because the image is longer than the stock firmware. The bootloader accepted that
on the unit this was developed on; see [the status in the reference](reference-dual.md) for what has and
has not been tried on hardware.

What you will see: `application running -> bootloader (0xF2)`, the blocks counting up (about 36 s),
`ACCEPTED (bStatus=0)`, `the application is running again`. **Then unplug and replug the USB cable**: on
the development unit the first start after a download comes up with dead knobs and display until then.

## 4. A user program to live in

The mode is on while the device is in **user program 1**. If your MiniLab 3 has no user program yet,
make one: in Arturia's **MIDI Control Center**, save any MiniLab 3 template into the device's user
memory. (It can also be done over SysEx -- [protocols](protocols.md), section 3 -- but read before you
write there.) Then cycle to it on the device with **Shift + pad 3**: Arturia -> DAW -> user program 1.

## 5. Play

Pads 1-7 play the chords of the key, pad 8 the first chord an octave up, the keyboard single notes.
Turn a knob to see its name and value on the display: transpose, chord type, inversion, notes per chord,
pad octave, keyboard octave, scale mode, velocity. The main encoder changes the chord type. The whole
table is in [the reference](reference-dual.md).

## 6. Watch it

```bash
python3 tools/mididump.py
```

prints every marker (`标记值 S +3: ...` = scale mode 3) and decodes the black box's records: `活着` = alive
(no fault since power-on), a fault record with the exact address if there ever is one, and the echo record
that proves the device executes the image you flashed (`回读 == 镜像`).

## Back to stock, and out of trouble

```bash
python3 tools/flash.py firmware/fw1_official.bin       # stock length: no --extended, no stamp needed
```

then unplug and replug. If the device does not show up at all: unplug, hold **Shift + Hold**, plug in --
that starts the bootloader whatever is in the application area -- and flash the stock image.

| Symptom | Meaning | What to do |
|---|---|---|
| after the flash: knobs, keys and display dead | the known first-start freeze | unplug and replug |
| `!! no MiniLab 3 found (1C75:020B)` | not plugged in, or an application that does not start | Shift + Hold, plug in; flash stock |
| `REJECTED (bStatus=10)` | the bootloader refused the image | flash stock; if it was a build of this repository, open an issue with the build's output |
| `!! the extended image did not pass the gates` | no or stale `.verified` stamp | rebuild; do not use `--unverified` |
| pads play stock notes, no popups | not in user program 1 | Shift + pad 3 |

## Make it yours

The reference is meant to be changed. [The tutorial](tutorial-adding-a-feature.md) adds a knob function
step by step (the scale mode of knob 7, as it really happened), and [AGENTS.md](../../AGENTS.md) tells an AI
agent how to work in this repository.

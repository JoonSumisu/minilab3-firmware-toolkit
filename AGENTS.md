# AGENTS.md

Instructions for AI agents (and for anyone who edits this repository like one). Read this file first; it
is short on purpose and points at the documents that have the details.

[中文版](AGENTS.zh-CN.md)

## What this repository is

A toolchain that adds features to the firmware of the Arturia MiniLab 3 without its source code: our
Thumb assembly is linked into the free flash behind the stock application, the stock image gets eight
four-byte hooks, and gates (a static verifier, a Cortex-M0 emulator, a mutation test) refuse to let a
wrong image exist. One reference feature -- "Dual Keyboard", pads play chords -- shows how.

The stock firmware is not in this repository and must never be put there. The user supplies
`firmware/fw1_official.bin` with `tools/extract_fw.py` from Arturia's update package.

## Read in this order

1. `docs/en/internals.md` -- the device: flash map, image header, RAM, where the events pass, hook form.
2. `docs/en/pitfalls.md` -- part A are rules and binding for you; part B explains why the code looks the
   way it does; part C lists routes that are closed (do not reopen them).
3. `docs/en/reference-dual.md`, then the comment at the top of each file in `src/` -- the headers are the
   real design documents.
4. `docs/en/tutorial-adding-a-feature.md` -- a complete change, step by step.
5. `tools/ml3x_layout.py` -- the single source of every shared number.

Chinese versions of the documents are in `docs/zh-CN/`.

## Rules that are not negotiable

* **One source of truth.** A number used by two files lives in `tools/ml3x_layout.py`. No bare layout
  number in a `.S` file, no `.equ` that overrides a layout constant, no hand-edited include file
  (`build/gen/*.inc` are generated). Never bypass a gate (`--unverified`, editing the stamp, deleting a
  check).
* **The bootloader area (`< 0x08008800`) is never written. An image never reaches `0x0803B800`.**
* **Our code runs in thread context only.** Nothing we add sends MIDI or touches stock state from an
  interrupt or exception handler. The SysTick and PendSV routes were tried and removed (pitfalls B3).
* **Hook form:** a `bl` right after the stock prologue, never a `b.w` over the entry (pitfalls B1).
* **Every stock address is pinned** in the layout together with the bytes it was read from, and the
  verifier compares them with the stock image. A stock address without a pin is a bug.
* **A change is complete only when every gate was taught about it** (verifier pins, emulator tests,
  mutant entries, listener marker names) and all of them pass. See "Definition of done".
* **Never flash unless the user asked for it in plain words, in the current conversation.** An earlier
  "flash it" does not carry over to the next image.
* **Never commit firmware, images, stamps or `build/`.**

## Environment

* Python with `requirements.txt` (capstone, unicorn, rtmidi) in one virtual environment; every tool runs
  under that interpreter. `tools/build.py` starts the emulator with `sys.executable`, so build with the
  venv's Python.
* GNU Arm toolchain on the PATH (`arm-none-eabi-as` ...) or `$ML3X_TOOLCHAIN=<dir with bin/>`.
* `firmware/fw1_official.bin` must exist (`python3 tools/extract_fw.py <file.mnl3>`).
* Only `tools/ml3x_paths.py` knows paths. The repository can be cloned anywhere.

## Commands

```bash
python3 tools/build.py                 # gates 1-4; ~5 min; writes build/fw1_dual.bin + .verified
python3 tools/build.py mymod           # the same sources under another image name
python3 tools/verify.py                # gate 2 alone (needs a built image)
python3 tools/emu.py                   # gate 3 alone
python3 tools/mutate.py --check        # the mutation table against the sources (seconds)
python3 tools/mutate.py                # all mutants, ~30 min; sources are off-limits meanwhile
python3 tools/flash.py build/fw1_dual.bin --extended --check    # offline
python3 tools/flash.py build/fw1_dual.bin --extended            # flash (ask first)
python3 tools/mididump.py              # listen: markers, black-box records
python3 tools/p42.py read 08401300     # SysEx: read / send device parameters
python3 tools/disasm.py 0x080132EC     # listing of a stock function
python3 tools/faultdecode.py 0803739A 080132F5   # where the addresses of a fault record are
```

The tools print Chinese and English mixed. The exit code decides; the lines starting with `!!` name the
failure; the emulator's last line must end with `0 处不一致` (0 mismatches).

## Workflow for a change

1. **Understand before editing.** Read the stock code you want to hook or call (`tools/disasm.py`,
   `tools/stock_functions.csv`). Decide which of the six hook sites the feature belongs to.
2. **Layout first.** Add constants, tables, `check()` invariants and `ASM` exports in
   `tools/ml3x_layout.py`. Assemble early: `python3 tools/build.py` fails fast on layout errors.
3. **Code second**, in the form of its neighbours. Keep every stack frame a multiple of 8 at call
   boundaries, never read `r0-r3` / `r12` after a call without rewriting them, keep literal pools within
   1 KB, use trampolines for far branches.
4. **Teach the verifier**: `DATA_NAMES` for new read-only symbols, `calls(fn)` counts for every call you
   added or removed, the Python model, sequence checks. Read each `[FAIL]` line: it says what it wants.
5. **Teach the emulator**: a behaviour test for the new function (state in, MIDI / popup / marker /
   LEDs / stack out), the model comparison, and -- if a stock function is called differently -- its stub.
6. **Teach the listener**: the marker's name in `tools/ml3record.py`.
7. **Mutants**: add at least one "typo" per new decision (wrong shift, wrong mask, a missing call, a
   wrong table entry). `--check` first. Rebuild, put the image's sha256 into `GOOD` in `tools/mutate.py`.
8. **Build until it passes, then run the mutation test** when the sources can be left alone.
9. **Ask before flashing.** After a flash: remind the user to unplug and replug USB, then listen with
   `tools/mididump.py` and report what the device actually sent.
10. **Update the documentation**, in both languages (see below).

Edit one place at a time and run the build after each step; a batch of edits that fails three gates at
once costs more than three builds.

## Definition of done

- [ ] `python3 tools/build.py` exits 0 and prints `all gates passed` with the new sha256.
- [ ] The verifier's count went up (or you can explain why not) and no check was deleted or loosened.
- [ ] The emulator has a test that fails if the new code is removed.
- [ ] `python3 tools/mutate.py --check` is clean; the mutation run ends with `没拦住: 0 / N` and the
      same sha256 as before it.
- [ ] `docs/en/` and `docs/zh-CN/` both describe the change (or the file header in `src/` does, and the
      docs still tell the truth).
- [ ] If it was flashed: what was observed on the device is written down -- and nothing more. "Passes
      the gates" and "works on the device" are different sentences.

## Documentation

* English in `docs/en/`, Chinese in `docs/zh-CN/`, same file names, links to each other at the top.
  `README.md` (English) and `README.zh-CN.md` are the entry points.
* Keep both versions in step: a change to one is a change to both.
* The file headers in `src/` are part of the documentation. When a design decision changes, the header
  changes with it.
* State facts and assumptions apart. If something was only read from a disassembly, say so; if it was
  seen on a device, say so. Never write "verified" for something the emulator alone showed.

## Things that will waste your time

* Trusting the emulator about a *form* that is known to die on the device (hook entry with `b.w`,
  interrupt-context sends). The emulator tests logic, not silicon.
* A source edited twice within a second to the same size: Python keeps the old bytecode. `build.py`
  clears `__pycache__`; if an edit "does nothing", delete the directory.
* Editing, building or flashing while `tools/mutate.py` runs: the sources are mutated at that moment.
  Stop the run (Ctrl-C) first; it restores the sources.
* Opening the stock firmware in a debugger and expecting symbols: there are none. Everything is
  `FUN_<address>`; `tools/stock_functions.csv` and `tools/litscan.json` are the map.
* A pad, knob or LED id typed from memory: they are pinned in the layout with the stock bytes that
  prove them (`STOCK`, `STOCK_WORDS`, `STOCK_TABLES`).
* Reopening a closed route (pitfalls C): SWD, DFU read-out, the application writing its own flash.

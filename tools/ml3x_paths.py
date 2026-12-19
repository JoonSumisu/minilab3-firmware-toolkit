"""The one module that knows where things live; every other tool asks here, so the repository can sit anywhere.

    ROOT/
      firmware/   the stock firmware you supply yourself (it is never shipped with this repository)
      src/        our extension: ml3x_chordsel.S, ml3x_dual.S, ml3x_diag.S and the linker script ml3x.ld
      tools/      this directory (plain Python)
      build/      everything the build makes: images, .verified stamps, ELF files, generated include files
      docs/       documentation (English and Chinese)

The base image our hooks are patched into is the stock MiniLab 3 firmware "fw1" build 1466, unmodified.
tools/extract_fw.py takes it out of Arturia's .mnl3 update package and checks its sha256; tools/build.py
refuses any other base unless --any-base is given, because every stock address in tools/ml3x_layout.py was
read from exactly this build."""
import glob
import hashlib
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + '/'
TOOLS, SRC, BUILD, FIRMWARE = ROOT + 'tools/', ROOT + 'src/', ROOT + 'build/', ROOT + 'firmware/'
GEN = BUILD + 'gen/'                       # the include files tools/ml3x_layout.py generates
OFFICIAL = FIRMWARE + 'fw1_official.bin'   # written by tools/extract_fw.py
OFFICIAL_SHA256 = '793bf7e6a73ab558166c77cab21e84f1bf6ea494ae56837020b22ab096cc4977'   # fw1 2.0 build 1466 (2024-12-16)
IMAGE_LEN = 190908                         # the stock image: 0x40-byte header + 190844 payload bytes
FLASH0 = 0x080087C0                        # the flash address of image byte 0 (byte 0x40 = 0x08008800 = the app)
EXT_START = 0x0803717C                     # first flash byte behind the stock payload: our code is linked from here
LITSCAN = TOOLS + 'litscan.json'           # call / literal cross-reference of the stock code (read by tools/verify.py)
STOCK_FUNCTIONS = TOOLS + 'stock_functions.csv'   # entry, size and name of every stock function
DEFAULT_NAME = 'dual'
NAME_RE = re.compile(r'[a-z0-9][a-z0-9_]{0,15}')


def check_name(name):
    """an image name (letters, digits, underscore): it becomes build/fw1_<name>.bin and build/ml3x_<name>.elf"""
    if not NAME_RE.fullmatch(name or ''):
        sys.exit('!! bad image name %r (letters, digits, underscore; default: %s)' % (name, DEFAULT_NAME))
    return name


def image_path(name):
    return BUILD + 'fw1_%s.bin' % name


def stamp_path(name):
    return image_path(name) + '.verified'


def elf_path(name):
    return BUILD + 'ml3x_%s.elf' % name


def sha256(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def base_image(path=None, any_base=False):
    """the image our hooks are patched into: the official fw1, unless path names another one.
    Another base is only accepted with any_base=True: every stock address was read from the official build
    (tools/verify.py still compares each hooked byte with the bytes it was read from)."""
    path = os.path.abspath(path or OFFICIAL)
    if not os.path.exists(path):
        sys.exit('!! base image missing: %s\n   run:  python3 tools/extract_fw.py <minilab-3_Firmware_Update_1.2.0.mnl3>' % path)
    digest = sha256(path)
    if digest != OFFICIAL_SHA256 and not any_base:
        sys.exit('!! %s is not the official MiniLab 3 fw1 build 1466 (sha256 %s...);\n   pass --any-base to build on it anyway' % (path, digest[:16]))
    return path


def toolchain():
    """prefix of the GNU Arm toolchain binaries (arm-none-eabi-as / ld / objcopy / nm):
    $ML3X_TOOLCHAIN (a directory with bin/), else arm-none-eabi- on the PATH, else an Arm toolchain under
    /Applications (the macOS installer)"""
    d = os.environ.get('ML3X_TOOLCHAIN')
    if d:
        pre = os.path.join(d, 'bin', 'arm-none-eabi-')
        if os.path.exists(pre + 'as'):
            return pre
        sys.exit('!! $ML3X_TOOLCHAIN=%s has no bin/arm-none-eabi-as' % d)
    if shutil.which('arm-none-eabi-as'):
        return 'arm-none-eabi-'
    found = sorted(glob.glob('/Applications/*arm-none-eabi*/*/gcc/bin/arm-none-eabi-as') + glob.glob('/Applications/*arm-none-eabi*/bin/arm-none-eabi-as'))
    if found:
        return os.path.dirname(found[-1]) + '/arm-none-eabi-'
    sys.exit('!! ARM GNU toolchain not found (arm-none-eabi-as): install it (macOS: brew install arm-none-eabi-gcc)\n'
             '   or point $ML3X_TOOLCHAIN at the directory that holds bin/')


def make_dirs():
    for d in (BUILD, GEN):
        os.makedirs(d, exist_ok=True)


def parse_args(argv):
    """the options every build-chain tool understands: (name, base path or None, any_base)"""
    name, base, any_base = DEFAULT_NAME, None, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--any-base':
            any_base = True
        elif a == '--base' and i + 1 < len(argv):
            base, i = argv[i + 1], i + 1
        elif a.startswith('--base='):
            base = a[len('--base='):]
        elif a.startswith('-'):
            sys.exit('!! unknown option %s' % a)
        else:
            name = a
        i += 1
    return check_name(name), base, any_base

#!/usr/bin/env python3
"""Take the stock firmware out of Arturia's MiniLab 3 update package and check that it is the right one.

The .mnl3 package is a plain ZIP: info.json plus the raw images (fw1 for the main processor, fw2 for the
other one).  This repository builds on fw1 2.0 build 1466 (2024-12-16) and on nothing else: every stock
address in tools/ml3x_layout.py was read from that build, so the image's sha256 is checked here.

usage: python3 tools/extract_fw.py <minilab-3_Firmware_Update_1.2.0.mnl3>          (the package: writes firmware/fw1_official.bin)
       python3 tools/extract_fw.py <MiniLab3_fw_1__fw1_2_0_1466__2024_12_16.bin>   (already unpacked: checked and copied)
       python3 tools/extract_fw.py <directory that holds either of them>
Where to get the package: Arturia's support pages for the MiniLab 3 (see docs/en/getting-started.md).
The firmware is Arturia's copyrighted software: it is not part of this repository and must not be committed."""
import hashlib
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ml3x_paths import IMAGE_LEN, OFFICIAL, OFFICIAL_SHA256

FW1_NAME = 'MiniLab3_fw_1__fw1_2_0_1466__2024_12_16.bin'


def die(msg):
    sys.exit('!! ' + msg)


def accept(blob, where):
    """the fw1 image: length and sha256 checked"""
    if len(blob) != IMAGE_LEN:
        die('%s: %d bytes, the fw1 image of this repository has %d (another firmware version?)' % (where, len(blob), IMAGE_LEN))
    digest = hashlib.sha256(blob).hexdigest()
    if digest != OFFICIAL_SHA256:
        die('%s: sha256 %s is not fw1 2.0 build 1466 (%s)\n   every stock address in tools/ml3x_layout.py belongs to that build; another version needs a new analysis'
            % (where, digest, OFFICIAL_SHA256))
    return blob


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 3
    src = sys.argv[1]
    if os.path.isdir(src):                    # a directory: the unpacked fw1 image, or else the package
        if os.path.exists(os.path.join(src, FW1_NAME)):
            src = os.path.join(src, FW1_NAME)
        else:
            packs = sorted(n for n in os.listdir(src) if n.endswith('.mnl3'))
            src = os.path.join(src, packs[0]) if packs else os.path.join(src, 'missing')
    if zipfile.is_zipfile(src):
        z = zipfile.ZipFile(src)
        info = json.loads(z.read('info.json'))
        fw1 = [i['file_name'] for i in info['images'] if i['file_name'].startswith('MiniLab3_fw_1')]
        if len(fw1) != 1:
            die('%s: info.json lists no single fw_1 image (%s)' % (src, fw1))
        where, blob = '%s:%s' % (os.path.basename(src), fw1[0]), z.read(fw1[0])
    elif os.path.isfile(src):
        where, blob = os.path.basename(src), open(src, 'rb').read()
    else:
        die('not a file: %s' % src)
    blob = accept(blob, where)
    os.makedirs(os.path.dirname(OFFICIAL), exist_ok=True)
    if os.path.abspath(src) != os.path.abspath(OFFICIAL):
        open(OFFICIAL, 'wb').write(blob)
    print('%s\n   = %s  (%d B, sha256 %s)\n   written to %s' % (where, 'fw1 2.0 build 1466', len(blob), OFFICIAL_SHA256, OFFICIAL))
    return 0


if __name__ == '__main__':
    sys.exit(main())

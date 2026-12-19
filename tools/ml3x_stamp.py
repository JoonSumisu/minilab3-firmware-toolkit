"""build/fw1_<name>.bin.verified -- the stamp tools/build.py writes only after all its gates passed
(layout self-check + static verification + emulator): the image's sha256 and size and the sha256 of every
source it was built from (paths relative to the repository root).
tools/flash.py refuses an extended image without a matching stamp; tools/mididump.py prints which stamped
image it decodes for."""
import hashlib
import json
import os


def digest(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def stamp_path(image):
    return image + '.verified'


def write(image, info):
    """stamp the image that was just built (info: name, built, gates, layout_sha256, sources)"""
    info = dict(info, image=os.path.basename(image), size=os.path.getsize(image), sha256=digest(image))
    open(stamp_path(image), 'w').write(json.dumps(info, ensure_ascii=False, indent=1) + '\n')
    return info


def problem(image, blob, root=None):
    """(why the image must not be flashed or None, [sources changed since the stamp was written])
    blob = the image's bytes as they will be flashed; root = the repository root the stamped sources live in
    (None = do not look)"""
    sp = stamp_path(image)
    if not os.path.exists(sp):
        return 'no .verified stamp %s (only tools/build.py writes it, after its three gates)' % sp, []
    try:
        info = json.load(open(sp))
        ok = isinstance(info, dict) and info['sha256'] == hashlib.sha256(blob).hexdigest() and info['size'] == len(blob)
        sources = info.get('sources', {})
    except (ValueError, KeyError, TypeError, OSError) as e:
        return 'the stamp cannot be read (%s)' % e, []
    if not ok:
        return 'stamp and image differ: stamp %s / %s B, image %s / %d B' % (
            info.get('sha256'), info.get('size'), hashlib.sha256(blob).hexdigest(), len(blob)), []
    stale = sorted(n for n, h in sources.items() if not root or not os.path.exists(os.path.join(root, n)) or digest(os.path.join(root, n)) != h)
    return None, stale


def info(image):
    """the stamp's dict or None"""
    try:
        return json.load(open(stamp_path(image)))
    except (OSError, ValueError):
        return None

"""The MiniLab 3 bootloader over USB (libusb through ctypes: no Python USB package is needed).

The stock application and the DFU bootloader both enumerate as 1C75:020B; they are told apart by their
interfaces: the application has several, the bootloader exactly one, of class 0xFE (DFU).
The application enters the bootloader on the class request 0xF2 (a soft reset into the bootloader, which
stays there until it is told to start an application), the bootloader starts the application on 0xF3.
A download follows the sequence of Arturia's MIDI Control Center (used by tools/flash.py):
wait for dfuIDLE -> 0xF4 -> one DNLOAD block (wTransferSize bytes) after the other, each followed by
GETSTATUS (polling while dfuDNBUSY) -> a zero-length DNLOAD -> GETSTATUS until the manifest phase is over.
The last GETSTATUS answers (bStatus, bwPollTimeout, bState, iString): bStatus 0 or 2 = accepted,
10 (dfuERROR) = rejected."""
import ctypes
import ctypes.util
import struct
import sys
import time

VID, PID = 0x1C75, 0x020B


def _load_libusb():
    cands = []
    try:
        found = ctypes.util.find_library('usb-1.0')
        if found:
            cands.append(found)
    except Exception:
        pass
    cands += ['libusb-1.0.dylib', 'libusb-1.0.so', 'libusb-1.0.so.0', '/opt/homebrew/lib/libusb-1.0.dylib',
              '/usr/local/lib/libusb-1.0.dylib', '/opt/homebrew/opt/libusb/lib/libusb-1.0.dylib']
    for c in cands:
        try:
            return ctypes.cdll.LoadLibrary(c)
        except OSError:
            continue
    sys.exit('!! libusb 1.0 not found (macOS: brew install libusb; Debian / Ubuntu: apt install libusb-1.0-0)')


LIB = _load_libusb()
LIB.libusb_control_transfer.argtypes = [
    ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16,
    ctypes.c_uint16, ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint]
LIB.libusb_control_transfer.restype = ctypes.c_int
LIB.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
LIB.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_ushort, ctypes.c_ushort]
LIB.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
LIB.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
LIB.libusb_close.argtypes = [ctypes.c_void_p]
if hasattr(LIB, 'libusb_set_auto_detach_kernel_driver'):      # libusb >= 1.0.16; Linux needs it where a kernel driver owns the interface
    LIB.libusb_set_auto_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
    LIB.libusb_set_auto_detach_kernel_driver.restype = ctypes.c_int

CTX = ctypes.c_void_p()
assert LIB.libusb_init(ctypes.byref(CTX)) == 0, 'libusb_init failed'


class H:
    """handle of the bootloader: every transfer claims interface 0 for its duration (as MCC does)"""
    def __init__(self):
        self.dev = LIB.libusb_open_device_with_vid_pid(CTX, VID, PID)
        if not self.dev:
            raise RuntimeError('device not present')
        if hasattr(LIB, 'libusb_set_auto_detach_kernel_driver'):
            LIB.libusb_set_auto_detach_kernel_driver(self.dev, 1)

    def ctrl(self, is_in, req, wv, data, wl, timeout=10000):
        LIB.libusb_claim_interface(self.dev, 0)
        buf = ctypes.create_string_buffer(bytes(data), len(data)) if isinstance(data, (bytes, bytearray)) else data
        p = ctypes.cast(buf, ctypes.c_void_p) if buf is not None else None
        rc = LIB.libusb_control_transfer(self.dev, 0xA1 if is_in else 0x21, req, wv, 0, p, wl, timeout)
        LIB.libusb_release_interface(self.dev, 0)
        return rc, buf.raw[:rc] if (is_in and rc > 0 and buf is not None) else None

    def getstatus(self):
        """(bStatus, bwPollTimeout us, bState, iString) or None"""
        rc, raw = self.ctrl(True, 3, 0, ctypes.create_string_buffer(6), 6)
        if rc != 6:
            return None
        b = struct.unpack('<B3sBB', raw)
        return (b[0], int.from_bytes(b[1], 'little'), b[2], b[3])

    def close(self):
        LIB.libusb_close(self.dev)


def _config():
    """the raw configuration descriptor of the device with the stock identity, or None"""
    dev = LIB.libusb_open_device_with_vid_pid(CTX, VID, PID)
    if not dev:
        return None
    buf = ctypes.create_string_buffer(1024)
    n = LIB.libusb_control_transfer(dev, 0x80, 6, 0x0200, 0, buf, 1024, 2000)
    LIB.libusb_close(dev)
    return buf.raw[:n] if n >= 9 else None


def interfaces():
    """(number of interfaces, [(number, class, subclass), ...]) or None when the device is absent"""
    raw = _config()
    if raw is None:
        return None
    nifc = raw[4]
    ifaces = []
    i = 0
    while i + 2 <= len(raw) and len(ifaces) < nifc:
        bl, bt = raw[i], raw[i + 1]
        if bl < 2 or i + bl > len(raw):
            break
        if bt == 4:
            ifaces.append((raw[i + 2], raw[i + 5], raw[i + 6]))
        i += bl
    return nifc, ifaces


def transfer_size():
    """wTransferSize from the DFU functional descriptor (None when there is none)"""
    raw = _config()
    if raw is None:
        return None
    i = 0
    while i + 2 <= len(raw):
        bl, bt = raw[i], raw[i + 1]
        if bl < 2 or i + bl > len(raw):
            break
        if bt == 0x21 and bl >= 7:                # DFU functional descriptor
            return struct.unpack_from('<H', raw, i + 5)[0]
        i += bl
    return None


def mode():
    """'dfu' = the bootloader is running, 'app' = the application is running, 'gone' = neither is visible"""
    info = interfaces()
    if info is None:
        return 'gone'
    nifc, ifaces = info
    if nifc == 1 and ifaces and ifaces[0][1] == 0xFE:
        try:
            h = H()
        except RuntimeError:
            return 'gone'
        st = h.getstatus()
        h.close()
        if st and st[2] in (2, 4, 5, 6, 7, 8, 9, 10):
            return 'dfu'
        return 'gone'
    return 'app'


def to_dfu(timeout=30):
    """the running application -> the bootloader (request 0xF2 on one interface after the other)"""
    info = interfaces()
    if not info or not info[1]:
        return False
    fe = [x[0] for x in info[1] if x[1] == 0xFE and x[2] == 1]
    for ifc in fe + [0, 1, 2, 3]:
        if ifc > 31:
            continue
        dev = LIB.libusb_open_device_with_vid_pid(CTX, VID, PID)
        if not dev:
            continue
        if hasattr(LIB, 'libusb_set_auto_detach_kernel_driver'):
            LIB.libusb_set_auto_detach_kernel_driver(dev, 1)
        LIB.libusb_claim_interface(dev, ifc)
        rc = LIB.libusb_control_transfer(dev, 0x21, 0xF2, 0, ifc, None, 0, 3000)
        LIB.libusb_release_interface(dev, ifc)
        LIB.libusb_close(dev)
        t0 = time.time()
        while time.time() - t0 < 12:
            if mode() == 'dfu':
                return True
            time.sleep(0.4)
    return False


def boot_app(timeout=20):
    """the bootloader -> the application (request 0xF3); True once the application is visible"""
    try:
        h = H()
        h.ctrl(False, 0xF3, 0, None, 0)
        h.close()
    except RuntimeError:
        return False
    t0 = time.time()
    while time.time() - t0 < timeout:
        if mode() == 'app':
            return True
        time.sleep(0.5)
    return False


def download(blob, tag='image', log=print):
    """the whole image with the bootloader's protocol; -> the last GETSTATUS answer, or None"""
    xs = transfer_size() or 1024
    nb = -(-len(blob) // xs)
    log('%s: wTransferSize %d, %d B = %d blocks' % (tag, xs, len(blob), nb))
    h = H()
    # wait for dfuIDLE (clear an error state on the way)
    for _ in range(50):
        st = h.getstatus()
        if st is None:
            time.sleep(0.2)
            continue
        if st[2] == 10:
            h.ctrl(False, 4, 0, None, 0)          # DFU_CLRSTATUS
            continue
        if st[2] == 2:
            break
        time.sleep(0.2)
    else:
        h.close()
        raise RuntimeError('%s: dfuIDLE never reached' % tag)
    rc, _ = h.ctrl(False, 0xF4, 0, None, 0)       # start an image (MCC's request; wValue = image number 0)
    log('%s: 0xF4 rc=%s' % (tag, rc))
    t0 = time.time()
    for blk in range(nb):
        off = blk * xs
        chunk = blob[off:off + xs]
        rc, _ = h.ctrl(False, 1, blk, chunk, len(chunk))       # DFU_DNLOAD
        if rc != len(chunk):
            h.close()
            raise RuntimeError('%s: DNLOAD block %d rc=%s' % (tag, blk, rc))
        while True:                                             # GETSTATUS after every block; poll while dfuDNBUSY
            st = h.getstatus()
            if st is None:
                time.sleep(0.05)
                continue
            if st[2] == 4:
                time.sleep(max(0.002, st[1] / 1e6))
                continue
            break
        if st and st[2] == 10:
            h.close()
            raise RuntimeError('%s: block %d dfuERROR, bStatus=%s' % (tag, blk, st[0]))
        if blk % 32 == 0:
            log('%s: %d/%d  %ds' % (tag, blk, nb, time.time() - t0))
    rc, _ = h.ctrl(False, 1, nb, None, 0)                      # the end: a zero-length DNLOAD
    log('%s: end of file rc=%s' % (tag, rc))
    final = None
    for _ in range(120):                                        # the manifest phase: GETSTATUS until it is over
        st = h.getstatus()                                      # (the same handle: the bootloader answers until it is done)
        if st is None:
            break
        final = st
        if st[2] == 4:
            time.sleep(max(0.002, st[1] / 1e6))
            continue
        if st[2] in (3, 5, 6, 7, 8, 9):
            time.sleep(0.2)
            continue
        break
    h.close()
    log('%s: last GETSTATUS = (bStatus, bwPollTimeout, bState, iString) %s, %ds' % (tag, final, time.time() - t0))
    return final

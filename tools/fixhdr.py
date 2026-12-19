#!/usr/bin/env python3
"""只动本地文件: 按 bootloader 的真实校验逻辑(11-30 晚反汇编 sub_08001340 / sub_080014A0 / sub_080013B6)检查或修复镜像头。
   头(64B): u16 VID@0  u16 PID@2  u8 镜像选择@4(须 0)  u32 载荷长度@6  u8 载荷校验@10  u8 0x01@11
            u32 载荷起址@12(0x08008800)  u32 末址@16(0x0803FFF7)  ...  u8 头校验@63
   hdr[10] = (−Σ载荷字节) & 0xFF        hdr[63] = (−Σ hdr[0..62]) & 0xFF
   长度: 默认只认官方 190908; 加长镜像(载荷放进 app 后面的空闲区)要显式 extended=True / 命令行 --extended,
         载荷上限 0x33000(载荷末址 0x0803B800 = app 存储页起点, 绝不能伸进去)。
         ⚠ 放宽长度守卫 = 要刷非官方长度, 须先征得用户同意(加长镜像被 bootloader 接受与否尚未实测)。
用法: python3 -I tools/fixhdr.py --check [--extended] <镜像>...   只检查, 打印每项通过与失败原因, 全过退出 0
      python3 -I tools/fixhdr.py [--extended] <输入镜像> <输出镜像>   重算 hdr[10] / hdr[63] 后写出(载荷不动)"""
import struct
import sys

SIZE = 190908
APP_START, APP_END = 0x08008800, 0x0803FFF7
VID, PID = 0x1C75, 0x020B
MAX_PAYLOAD = 0x33000


def check(blob, extended=False):
    """返回失败原因列表(空 = 模拟 bootloader 全部放行)"""
    bad = []
    if not extended and len(blob) != SIZE:
        return ['长度 %d != %d(默认只认官方长度)' % (len(blob), SIZE)]
    if extended and not 0x40 < len(blob) <= 0x40 + MAX_PAYLOAD:
        return ['长度 %d 不在加长镜像范围 65..%d' % (len(blob), 0x40 + MAX_PAYLOAD)]
    h, pl = blob[:0x40], blob[0x40:]
    if ((-sum(h[:63])) & 0xFF) != h[63]:
        bad.append('头校验和: hdr[63]=%02X 应为 %02X' % (h[63], (-sum(h[:63])) & 0xFF))
    if struct.unpack_from('<H', h, 0)[0] != VID or struct.unpack_from('<H', h, 2)[0] != PID:
        bad.append('VID:PID = %04X:%04X 应为 1C75:020B' % (struct.unpack_from('<H', h, 0)[0], struct.unpack_from('<H', h, 2)[0]))
    if h[4] != 0:
        bad.append('镜像选择字节 hdr[4]=%02X 应为 00' % h[4])
    n = struct.unpack_from('<I', h, 6)[0]
    if n != len(pl):
        bad.append('长度字段 %d != 载荷实际 %d' % (n, len(pl)))
    if n > APP_END - APP_START:
        bad.append('长度 %d 超上限 %d' % (n, APP_END - APP_START))
    if n > MAX_PAYLOAD:
        bad.append('载荷 %d 超过 %d: 会伸进 app 存储页 0x0803B800' % (n, MAX_PAYLOAD))
    a, e = struct.unpack_from('<II', h, 12)
    if a != APP_START or e != APP_END:
        bad.append('起址/末址 %08X/%08X 应为 %08X/%08X' % (a, e, APP_START, APP_END))
    s = (-sum(pl)) & 0xFF
    if s != h[10]:
        bad.append('载荷校验: hdr[10]=%02X, 载荷实际 (−Σ)&0xFF=%02X' % (h[10], s))
    return bad


def fix(blob):
    b = bytearray(blob)
    b[10] = (-sum(b[0x40:])) & 0xFF
    b[63] = (-sum(b[:63])) & 0xFF
    return bytes(b)


if __name__ == '__main__':
    argv = sys.argv[1:]
    extended = '--extended' in argv
    a = [x for x in argv if x != '--extended']
    if not a or a[0] == '--check' and len(a) < 2 or a[0] != '--check' and len(a) != 2:
        print(__doc__)
        sys.exit(3)
    rc = 0
    if a[0] == '--check':
        for path in a[1:]:
            try:
                bad = check(open(path, 'rb').read(), extended)
            except OSError as e:
                print('%s: 读不了 %s' % (path, e))
                rc = 3
                continue
            print('%-44s %s%s' % (path.rsplit('/', 1)[-1], '模拟放行' if not bad else '模拟拒绝: ' + '; '.join(bad), '  (加长模式)' if extended else ''))
            rc = rc or (1 if bad else 0)
        sys.exit(rc)
    src = open(a[0], 'rb').read()
    out = fix(src)
    assert len(out) == len(src) and out[:10] == src[:10] and out[11:63] == src[11:63] and out[0x40:] == src[0x40:]
    bad = check(out, extended)
    assert not bad, bad
    open(a[1], 'wb').write(out)
    print('%s -> %s\n   hdr[10] %02X -> %02X   hdr[63] %02X -> %02X   模拟校验通过%s' % (
        a[0].rsplit('/', 1)[-1], a[1].rsplit('/', 1)[-1], src[10], out[10], src[63], out[63], '(加长模式)' if extended else ''))

# -*- coding: utf-8 -*-
"""读老格式 .xls（BIFF8，Excel 97-2003）里的字符串表，只用标准库。

中证指数官网的成分股名单是 .xls：成分股代码都是文本单元格，存在共享字符串表（SST）里，
所以读出 SST 就够了，不用解析每个单元格。

    strings = xls_strings(raw_bytes)
"""

import struct

ENDOFCHAIN, FREESECT = 0xFFFFFFFE, 0xFFFFFFFF


def _ole_stream(data, want=("Workbook", "Book")):
    """从 OLE2 复合文档里取出某个流（Workbook）的字节。"""
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("不是 OLE2 文件")
    ssz = 1 << struct.unpack_from("<H", data, 30)[0]
    mssz = 1 << struct.unpack_from("<H", data, 32)[0]
    n_fat, dir_start = struct.unpack_from("<I", data, 44)[0], struct.unpack_from("<I", data, 48)[0]
    cutoff, minifat_start = struct.unpack_from("<I", data, 56)[0], struct.unpack_from("<I", data, 60)[0]
    difat_start, n_difat = struct.unpack_from("<I", data, 68)[0], struct.unpack_from("<I", data, 72)[0]

    def sector(i):
        off = 512 + i * ssz
        return data[off:off + ssz]

    difat = list(struct.unpack_from("<109I", data, 76))
    nxt = difat_start
    for _ in range(n_difat):                          # 大文件的 FAT 表位置不在头里，在 DIFAT 扇区链上
        if nxt in (ENDOFCHAIN, FREESECT):
            break
        vals = struct.unpack("<%dI" % (ssz // 4), sector(nxt))
        difat += vals[:-1]
        nxt = vals[-1]
    fat = []
    for s in difat[:n_fat]:
        fat += struct.unpack("<%dI" % (ssz // 4), sector(s))

    def chain(start):
        out, seen = bytearray(), set()
        while start not in (ENDOFCHAIN, FREESECT) and start < len(fat) and start not in seen:
            seen.add(start)
            out += sector(start)
            start = fat[start]
        return bytes(out)

    dirs = chain(dir_start)
    entries = []
    for i in range(len(dirs) // 128):
        e = dirs[i * 128:(i + 1) * 128]
        nlen = struct.unpack_from("<H", e, 64)[0]
        name = e[:max(nlen - 2, 0)].decode("utf-16-le", "replace")
        start, size = struct.unpack_from("<I", e, 116)[0], struct.unpack_from("<I", e, 120)[0]
        entries.append((name, e[66], start, size))
    root = next((x for x in entries if x[1] == 5), None)
    for name, kind, start, size in entries:
        if kind != 2 or name not in want:
            continue
        if size >= cutoff or root is None:
            return chain(start)[:size]
        mini = chain(root[2])                         # 小于 cutoff 的流放在 mini stream 里
        minifat = struct.unpack("<%dI" % (len(chain(minifat_start)) // 4), chain(minifat_start))
        out, i = bytearray(), start
        while i not in (ENDOFCHAIN, FREESECT) and i < len(minifat):
            out += mini[i * mssz:(i + 1) * mssz]
            i = minifat[i]
        return bytes(out[:size])
    raise ValueError("xls 里没有 Workbook 流")


def xls_strings(data):
    """.xls 的共享字符串表 -> [字符串, ...]（按表里的顺序）。"""
    wb = _ole_stream(data)
    # 先把 SST 记录和跟在它后面的 CONTINUE 记录拼起来；记录边界上字符串的「是否双字节」标志会重新给一次
    pos, parts = 0, None
    while pos + 4 <= len(wb):
        rtype, rlen = struct.unpack_from("<HH", wb, pos)
        body = wb[pos + 4:pos + 4 + rlen]
        pos += 4 + rlen
        if rtype == 0x00FC:
            parts = [body]
        elif rtype == 0x003C and parts is not None:
            parts.append(body)
        elif parts is not None:
            break
    if not parts:
        return []
    total = struct.unpack_from("<I", parts[0], 4)[0]
    out, part, off = [], 0, 8

    def take(n):
        nonlocal part, off
        while off >= len(parts[part]) and part + 1 < len(parts):
            part, off = part + 1, 0
        b = parts[part][off:off + n]
        off += n
        return b

    for _ in range(total):
        if part >= len(parts):
            break
        cch = struct.unpack("<H", take(2))[0]
        flags = take(1)[0]
        rich = struct.unpack("<H", take(2))[0] if flags & 0x08 else 0
        ext = struct.unpack("<I", take(4))[0] if flags & 0x04 else 0
        chars, wide = [], flags & 0x01
        while len(chars) < cch:
            if off >= len(parts[part]) and part + 1 < len(parts):      # 字符串跨 CONTINUE：新记录开头重给标志
                part, off = part + 1, 0
                wide = parts[part][0] & 0x01
                off = 1
            left = len(parts[part]) - off
            need = cch - len(chars)
            if wide:
                n = min(need, left // 2)
                chars += parts[part][off:off + n * 2].decode("utf-16-le", "replace")
                off += n * 2
            else:
                n = min(need, left)
                chars += parts[part][off:off + n].decode("latin-1")
                off += n
            if n == 0:
                break
        take(rich * 4)
        take(ext)
        out.append("".join(chars))
    return out

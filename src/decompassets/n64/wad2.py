"""Quake-style WAD2 packages: a header, lumps, and a directory of 32-byte rows after them.

An N64 shooter keeps every map, texture and picture in one such package: nearly the whole cartridge showed as
unknown bytes. Each row gives a lump's place in the package, its stored size, its unpacked size, a type, a
compression number and a 16-byte name. The numbers are little-endian as the format was made, or big-endian.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'wad2'


def directory(image, base):
    """(byte order, directory offset, rows) of the package at `base`, or None."""
    if base % 4 or base+12 > len(image):
        return None
    for order in '<>':
        count, at = struct.unpack_from(order+'II', image, base+4)
        if not 1 <= count <= 16384 or at < 12 or base+at+32*count > len(image):
            continue
        rows = []
        for i in range(count):
            offset, stored, unpacked, kind, packing, pad, name = struct.unpack_from(
                order+'IIIBBH16s', image, base+at+32*i)
            name = name.split(b'\0')[0]
            if (pad or not name or any(c < 33 or c > 126 for c in name) or offset < 12
                    or offset+stored > at or (not packing and stored != unpacked)):
                break
            rows.append((offset, stored, unpacked, kind, packing, name.decode('ascii')))
        else:
            used = sorted((row[0], row[0]+row[1]) for row in rows if row[1])
            if used and all(end <= start for (_, end), (start, _) in zip(used, used[1:])):
                return order, at, rows
    return None


def regions(image, *, check=lambda: None):
    found, end = [], 0
    for match in re.finditer(b'WAD2', image):
        check()
        base = match.start()
        if base < end:
            continue
        package = directory(image, base)
        if not package:
            continue
        _, at, rows = package
        end = base+at+32*len(rows)
        found.append(dict(offset=base, size=12, kind='container', layout=LAYOUT,
                          label=f'WAD2 package ({len(rows):,} lumps)', confidence='validated',
                          reason='Every directory row places a named lump between this header and the directory, '
                                 'and no two overlap.'))
        found.append(dict(offset=base+at, size=32*len(rows), kind='container', layout=LAYOUT,
                          label='WAD2 directory', confidence='validated',
                          reason='The header points to these rows and every one is well formed.'))
        used = sorted((row for row in rows if row[1]), key=lambda row: row[0])
        following = [row[0] for row in used[1:]]+[at]
        for (offset, stored, unpacked, _, packing, name), limit in zip(used, following):
            # The few bytes that align the next lump belong to this one.
            size = limit-offset if limit-offset-stored < 16 else stored
            note = f' Stored compressed (method {packing}), {unpacked:,} bytes unpacked.' if packing else ''
            found.append(dict(offset=base+offset, size=size, kind='archive file', layout=LAYOUT,
                              label=f'WAD2 lump {name}', confidence='validated',
                              reason='A WAD2 directory row places this lump.'+note))
    return found

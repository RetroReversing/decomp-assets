"""Bounded decoder for size-prefixed, 30-token back-reference streams."""

import struct

from ..formats import AssetError


def decode(source, *, max_output=2 * 1024 * 1024, check=lambda: None):
    """Return decoded bytes and consumed length; trailing record padding is separate."""
    if len(source) < 8 or source[3] != 0:
        raise AssetError('Invalid compressed stream header.')
    size = int.from_bytes(source[:3], 'little')
    if not 0 < size <= max_output:
        raise AssetError('Compressed stream output size is outside the supported limit.')
    out = bytearray()
    pos = 4
    while len(out) < size:
        check()
        if pos + 4 > len(source):
            raise AssetError('Compressed stream ends before its control word.')
        control = int.from_bytes(source[pos:pos+4], 'big')
        pos += 4
        bits = control & 3
        shift = 14-bits
        mask = 0x3fff >> bits
        for index in range(30):
            if control & (0x80000000 >> index):
                if pos+2 > len(source):
                    raise AssetError('Compressed stream ends inside a back-reference.')
                token = int.from_bytes(source[pos:pos+2], 'big')
                pos += 2
                count, distance = (token >> shift)+3, (token & mask)+1
                if distance > len(out) or count > size-len(out):
                    raise AssetError('Compressed stream has an invalid back-reference.')
                for _ in range(count):
                    out.append(out[-distance])
            else:
                if pos >= len(source):
                    raise AssetError('Compressed stream ends inside a literal.')
                out.append(source[pos])
                pos += 1
            if len(out) == size:
                return bytes(out), pos
    return bytes(out), pos


def descriptors(image, *, check=lambda: None):
    """Find candidate flagged offset tables corroborated by cartridge-address code.

    A caller must independently validate each decoded resource against observed
    data; this structural evidence alone does not identify its content.
    """
    bases = set()
    for at in range(0, len(image)-8, 4):
        if not at & 0x3ffff:
            check()
        first, second = struct.unpack_from('>II', image, at)
        if first & 0xffff0000 != 0x3c040000 or second & 0xffff0000 != 0x24840000:
            continue
        low = second & 0xffff
        pointer = (((first & 0xffff) << 16) + (low if low < 0x8000 else low-0x10000)) & 0xffffffff
        if 0xb0000000 <= pointer < 0xb0000000+len(image):
            bases.add(pointer-0xb0000000)
    found = []
    pos = 0
    while (pos := image.find(b'\0\0\0\1', pos)) >= 0:
        check()
        table = pos
        pos += 4
        if table % 4 or table+64 > len(image):
            continue
        entries = struct.unpack_from('>16I', image, table)
        offsets = [value & ~1 for value in entries]
        if (sum(value & 1 for value in entries) < 8
                or any(not offsets[i] < offsets[i+1] <= len(image)
                       or offsets[i+1]-offsets[i] > 2*1024*1024 for i in range(15))):
            continue
        for base in bases:
            if base <= table+64 or base+offsets[1] > len(image):
                continue
            try:
                _, used = decode(memoryview(image)[base:base+offsets[1]], check=check)
            except AssetError:
                continue
            if used > offsets[1]:
                continue
            previous = entries[0]
            for index in range(1, (base-table)//4):
                if not index % 128:
                    check()
                value = struct.unpack_from('>I', image, table+index*4)[0]
                start, end = previous & ~1, value & ~1
                if not start < end <= len(image)-base or end-start > 2*1024*1024:
                    break
                if previous & 1:
                    found.append((base+start, base+end))
                previous = value
    return found
